"""Save visit summaries and list personal records."""

from __future__ import annotations

from typing import Any

from starlette.concurrency import run_in_threadpool

from core import db
from core.exceptions import ApplicationError
from modules.chat.chat_rules import signals
from modules.chat.service import _now_iso
from modules.chat.chat_rules import repository as assessments_repo
from modules.chat import repository as messages_repo
from modules.chat.utils import repository as records_repo
from modules.chat.utils.schemas import ReminderRequest
from modules.chat import repository as sessions_repo
from modules.chat.service import _authorize, _ensure_writable
from modules.chat.models import AI_DISCLOSURE, PLATFORM_LIMITS
from modules.user.models import User


def is_advice_message(message: dict[str, Any], card: dict[str, Any]) -> bool:
    if message["role"] != "assistant" or message["card_id"] != card["card_id"]:
        return False
    delivery = message["meta"].get("card_delivery")
    return delivery == "final" or (
        delivery is None and message["kind"] == "action_card"
        and (card["level"] != "undetermined" or not message["meta"].get("questions"))
    )


AMBIGUOUS_MEDICATION = (
    "加量", "减量", "换药", "停药", "停用", "漏用", "多吃", "少吃",
    "一次几片", "多少滴", "剂量不", "剂量改",
)


async def add_reminder(
    session_id: str, payload: ReminderRequest, user: User,
) -> dict[str, Any]:
    """记录一个提醒。

    只接受能指出来源的安排：原医嘱原文，或患者自己明确录入的计划。涉及加量、
    减量、换药、停药、漏用或剂量不明的，一律不记录成提醒，改为线下确认指引。
    """
    return await run_in_threadpool(_add_reminder, session_id, payload, user)


def _add_reminder(session_id: str, payload: ReminderRequest, user: User) -> dict[str, Any]:
    with db.transaction():
        session = _ensure_writable(_authorize(session_id, user))
        source = _reminder_source(session_id, payload)
        reminder = records_repo.add_reminder(
            session_id, due_text=payload.due_text, note=payload.note,
            source_kind=payload.source_kind, source_text=source,
            material_id=payload.material_id, material_line=payload.material_line,
            card_id=session.get("last_card_id"),
        )
    return {
        "reminder": reminder,
        "note": "平台已记录你设置的计划，这不代表已接诊、已预约或已到诊。",
    }


def _reminder_source(session_id: str, payload: ReminderRequest) -> str:
    source = payload.source_text
    if payload.material_id and payload.material_line:
        document = next((item for item in assessments_repo.list_materials(session_id)
                         if item["material_id"] == payload.material_id), None)
        if not document:
            raise ApplicationError(status_code=404, detail="记录不存在")
        lines = document["text"].splitlines()
        if payload.material_line > len(lines) or not lines[payload.material_line - 1].strip():
            raise ApplicationError(status_code=400, detail="原医嘱行号无效")
        source = lines[payload.material_line - 1]
        if payload.source_text and payload.source_text.strip() != source.strip():
            raise ApplicationError(status_code=409, detail="填写的原医嘱与所选行不一致，请核对原件")
        if "".join(payload.due_text.split()) not in "".join(source.split()):
            raise ApplicationError(status_code=409, detail="请核对所选原文，并照抄其中的复查时间")
    combined = f"{payload.due_text} {payload.note} {source}"
    if any(token in combined for token in AMBIGUOUS_MEDICATION):
        raise ApplicationError(
            status_code=409,
            detail=(
                "这条安排涉及停药、换药或剂量调整，软件不代为记录或执行。"
                "请向开方医生或药师确认原处方后再设置提醒。"
            ),
        )
    if payload.source_kind == "original_order" and not source:
        raise ApplicationError(
            status_code=400,
            detail="请填写原医嘱原文，提醒需要能指回原处方或原复查单。",
        )
    return source


def _onset_text(extracted: signals.Extracted) -> str:
    """把 onset 事实写成患者能读的一句。

    文本里读到的"突然/逐渐"直接照录；来自追问点选的只说明是确认过的结论，
    不额外推断时间。
    """
    facts = [fact for fact in extracted.facts if fact["subject"] == extracted.primary_subject]
    times = list(dict.fromkeys(fact["value"] for fact in facts if fact["key"] == "onset_time"))
    if times:
        return "、".join(times) + ("（有多条时间记录，请核对）" if len(times) > 1 else "")
    sudden = [
        fact for fact in facts
        if fact["key"] == "onset" and fact["value"] == "突然"
    ]
    if sudden and extracted.answered.get("sudden") == "no":
        return "发作方式有不同记录，请核对"
    for fact in reversed(facts):
        if fact.get("key") != "onset":
            continue
        value = fact.get("value")
        event = fact.get("event_time") or "unknown"
        if value == "突然":
            return f"突然发生（{event}）"
        if value == "逐渐":
            return f"逐渐发生（{event}）"
        if value == "有":
            return "突然发生（追问中确认）"
        if value == "否认":
            return "不是突然发生（追问中确认）"
        return str(value or "未确认")
    return "未确认"


def _build_summary(session_id: str, advice_message_id: str | None = None) -> dict[str, Any]:

    session = sessions_repo.get_session(session_id)
    if not session:
        raise ApplicationError(status_code=404, detail="记录不存在")
    facts = assessments_repo.list_facts(session_id)
    card = assessments_repo.latest_card(session_id)
    materials = assessments_repo.list_materials(session_id)
    reminders = records_repo.list_reminders(session_id)
    current = assessments_repo.load_input(session_id)
    messages = messages_repo.list_messages(session_id)
    if advice_message_id is not None:
        advice = messages_repo.get_message(session_id, advice_message_id)
        card = assessments_repo.get_card(advice["card_id"]) if advice and advice["card_id"] else None
        if not card or card["session_id"] != session_id or not is_advice_message(advice, card):
            raise ApplicationError(status_code=404, detail="记录不存在")
        decision = assessments_repo.get_decision(session_id, card["decision_id"])
        version = decision.get("input_version", 0) if decision else 0
        if version:
            current = {"complaint": "", "answers": {}, "flags": []}
            for event in assessments_repo.list_events(session_id):
                if event["version"] > version:
                    break
                current = assessments_repo.merge_input(current, **event["payload"])
            fact_ids = set(decision["fact_ids"])
            facts = [fact for fact in facts if fact["fact_id"] in fact_ids]
        future_material_ids = {message["meta"].get("material_id") for message in messages
                               if message["sequence"] > advice["sequence"]}
        messages = [message for message in messages if message["sequence"] <= advice["sequence"]]
        materials = [item for item in materials if item["material_id"] not in future_material_ids]
    extracted = signals.extract(current["complaint"], current["answers"], current["flags"])
    checks = [
        {**check, "message_id": message["id"], "created_at": message["created_at"]}
        for message in messages
        if message["role"] == "assistant"
        for check in message["meta"].get("material_checks", [])
    ]
    payload = {
        "session_id": session_id,
        "title": session["title"],
        "created_at": session["created_at"],
        "generated_at": _now_iso(),
        "ai_generated": True,
        "complaint": current["complaint"],
        "onset": _onset_text(extracted),
        "laterality": extracted.laterality,
        "facts": facts,
        "card": card,
        "materials": materials,
        "material_checks": checks,
        "material_comparisons": [
            message["meta"]["material_comparison"] for message in messages
            if message["role"] == "assistant" and message["meta"].get("material_comparison")
        ],
        "reminders": reminders,
        "disclosure": AI_DISCLOSURE,
        "limits": list(PLATFORM_LIMITS),
    }
    if advice_message_id is not None:
        payload["advice_message_id"] = advice_message_id
        payload["advice"] = advice["meta"].get("advice")
        payload["advice_text"] = advice["text"]
    return payload


async def summary(session_id: str, user: User,
                  advice_message_id: str | None = None) -> dict[str, Any]:
    return await run_in_threadpool(_save_summary, session_id, user, advice_message_id)


async def personal_records(user: User) -> dict[str, Any]:
    return await run_in_threadpool(
        records_repo.list_personal_records, user_id=user["id"], guest_key=None,
    )


def _save_summary(session_id: str, user: User,
                  advice_message_id: str | None) -> dict[str, Any]:
    with db.transaction():
        _authorize(session_id, user)
        if advice_message_id is not None:
            previous = records_repo.summary_for_advice(session_id, advice_message_id)
            if previous:
                return {"summary": previous["payload"], "summary_id": previous["summary_id"]}
        payload = _build_summary(session_id, advice_message_id)
        stored = records_repo.add_summary(session_id, payload)
    return {"summary": payload, "summary_id": stored["summary_id"]}
