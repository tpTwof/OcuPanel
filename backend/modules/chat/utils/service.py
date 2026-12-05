"""提醒、摘要和个人记录。

摘要就是「把这条建议的全文存一份」：不重建主诉、事实、资料和提醒，也不调用模型。
"""

from __future__ import annotations

from typing import Any

from starlette.concurrency import run_in_threadpool

from core import db
from core.exceptions import ApplicationError
from modules.chat import repository as messages_repo
from modules.chat.models import AI_DISCLOSURE, PLATFORM_LIMITS
from modules.chat.service import _authorize, _ensure_writable, _now_iso
from modules.chat.utils import repository as records_repo
from modules.chat.utils.schemas import ReminderRequest
from modules.user.models import User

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
        _ensure_writable(_authorize(session_id, user))
        source = _reminder_source(payload)
        reminder = records_repo.add_reminder(
            session_id, due_text=payload.due_text, note=payload.note,
            source_kind=payload.source_kind, source_text=source,
        )
    return {
        "reminder": reminder,
        "note": "平台已记录你设置的计划，这不代表已接诊、已预约或已到诊。",
    }


def _reminder_source(payload: ReminderRequest) -> str:
    source = payload.source_text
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


def _build_summary(session_id: str, advice_message_id: str | None) -> dict[str, Any]:
    session = messages_repo.get_session(session_id)
    if not session:
        raise ApplicationError(status_code=404, detail="记录不存在")
    message = None
    if advice_message_id is not None:
        message = messages_repo.get_message(session_id, advice_message_id)
        if not message or message["role"] != "assistant" or message["kind"] != "advice":
            raise ApplicationError(status_code=404, detail="记录不存在")
    return {
        "session_id": session_id,
        "title": session["title"],
        "created_at": session["created_at"],
        "generated_at": _now_iso(),
        "ai_generated": True,
        "advice_message_id": advice_message_id,
        "advice_text": message["text"] if message else "",
        "degraded": bool(message and message["meta"].get("degraded")),
        "disclosure": AI_DISCLOSURE,
        "limits": list(PLATFORM_LIMITS),
    }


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
