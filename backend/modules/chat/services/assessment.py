"""根据本地规则生成评估并保存可回溯的决定和行动卡。"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime
from time import perf_counter
from typing import Any

from core import config, db
from modules.conversation import service as conversations
from modules.chat.repositories import (
    sessions as sessions_repo,
    messages as messages_repo,
    assessments as assessments_repo,
)
from modules.chat.llm import platform_client
from modules.chat.utils import actions, narrative, signals, triage
from modules.chat.models import CareDecision, LEVEL_LABEL, RuleRef, more_urgent
from modules.chat.utils.safety_rules import RULE_VERSION

from modules.chat.services.disclosure import AI_DISCLOSURE


logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _retain_referral(session_id: str, decision: CareDecision,
                     extracted: signals.Extracted) -> CareDecision:
    previous = assessments_repo.previous_referral(session_id)
    if not previous or more_urgent(decision.level, previous["level"]) == decision.level:
        return decision
    return replace(
        decision,
        level=previous["level"],
        rules=tuple(RuleRef(**ref) for ref in previous["rules"]),
        missing=triage._missing_for(
            previous["level"], extracted, extracted.laterality_conflict,
            config.PATIENT_MAX_QUESTIONS,
        ),
        fact_ids=tuple(dict.fromkeys((*decision.fact_ids, *previous["fact_ids"]))),
        allowed_actions=tuple(previous["allowed_actions"]),
        rationale=previous["rationale"],
        retained_from_decision_id=previous.get("retained_from_decision_id") or previous["decision_id"],
    )


@dataclass
class Assessment:
    response: dict[str, Any]
    decision: CareDecision
    decision_id: str


def _evaluate(session_id: str) -> Assessment:
    """在输入事务内完成确定性分级和行动卡保存。"""
    started = perf_counter()
    data = assessments_repo.load_input(session_id)
    extracted = signals.extract(data["complaint"], data["answers"], data["flags"])
    event = assessments_repo.latest_event(session_id)
    version = event["version"] if event else 0
    current_facts = [fact for fact in extracted.facts if fact["source_ref"] != "结构化追问选项"]
    submitted_answers = event["payload"].get("answers", {}) if event else data["answers"]
    for fact in signals.extract("", submitted_answers).facts:
        fact["source_ref"] += f"（输入版本 {version}）"
        fact["subject"] = extracted.primary_subject
        current_facts.append(fact)
    assessments_repo.add_facts(session_id, current_facts)

    facts = assessments_repo.list_facts(session_id)
    decision = triage.decide(
        extracted,
        generated_at=_now_iso(),
        input_version=version,
        max_questions=config.PATIENT_MAX_QUESTIONS,
    )
    current_refs = {(fact["key"], fact["source_ref"]) for fact in current_facts}
    effective_answers = {(fact["key"], fact["value"], fact["subject"])
                         for fact in extracted.facts if fact["source_ref"] == "结构化追问选项"}
    decision = replace(
        decision, event_id=event["id"] if event else None,
        fact_ids=tuple(fact["fact_id"] for fact in facts
                       if (fact["key"], fact["source_ref"]) in current_refs
                       or (extracted.laterality_conflict and fact["key"] == "laterality_conflict")
                       or (fact["source_ref"].startswith("结构化追问选项")
                           and (fact["key"], fact["value"], fact["subject"]) in effective_answers)),
    )
    decision = _retain_referral(session_id, decision, extracted)

    card_id = db.new_id()
    version = assessments_repo.next_card_version(session_id)
    card = actions.build_card(
        session_id=session_id,
        card_id=card_id,
        version=version,
        decision=decision,
        extracted=extracted,
        generated_at=decision.generated_at,
    )
    payload = card.to_dict()

    decision_id = assessments_repo.add_decision(
        session_id, decision.to_dict(), level=decision.level, input_version=decision.input_version,
    )
    payload["decision_id"] = decision_id
    assessments_repo.add_card(session_id, decision_id, card_id, version, payload)
    logger.info("patient_card session_id=%s level=%s rule_version=%s duration_ms=%.0f",
                session_id, decision.level, RULE_VERSION, (perf_counter() - started) * 1000)

    response = {
        "session": sessions_repo.get_session(session_id),
        "decision": {"decision_id": decision_id, **decision.to_dict()},
        "card": payload,
        "questions": [item.to_dict() for item in decision.missing],
        "facts": facts,
        "degraded": False,
        "disclosure": AI_DISCLOSURE,
    }
    return Assessment(response, decision, decision_id)


def _record_legacy_turn(
    assessment: Assessment, session: dict[str, Any], turn_text: str,
    *, material: dict[str, Any] | None = None, analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = assessment.response
    session_id = session["session_id"]
    card = result["card"]
    request = messages_repo.add_message(session_id, role="user", kind="input", text=turn_text)
    reply = messages_repo.add_message(
        session_id, role="assistant", kind="action_card", text=card["narrative"],
        card_id=card["card_id"], reply_to=request["id"],
        meta={"questions": result["questions"], "source": "template", "degraded": False,
              "event_id": assessment.decision.event_id, "material_analysis": analysis,
              "material_id": material["material_id"] if material else None},
    )
    if session.get("user_id") and session.get("conversation_id"):
        _record_transcript(
            session["user_id"], session["conversation_id"], card, turn_text, assessment.decision_id,
        )
    result["messages"] = messages_repo.list_messages(session_id)
    return reply


def _explain_legacy_turn(assessment: Assessment, reply: dict[str, Any]) -> dict[str, Any]:
    result = assessment.response
    if assessment.decision.level == "emergency":
        return result
    try:
        client = platform_client() if config.PATIENT_NARRATIVE_ENABLED else None
    except Exception:
        client = None
    text, source, model_failed = narrative.explain(
        decision=assessment.decision,
        client=client, max_chars=config.PATIENT_NARRATIVE_MAX_CHARS,
    )
    degraded = model_failed
    card = result["card"]
    card.update(narrative=text, narrative_source=source, degraded=degraded)
    result["degraded"] = result["decision"]["degraded"] = degraded
    reply.update(text=text, meta={**reply["meta"], "source": source, "degraded": degraded})
    result["messages"][-1] = reply
    try:
        with db.transaction():
            assessments_repo.update_explanation(assessment.decision_id, result["decision"], card, reply)
    except sqlite3.Error:
        card.update(narrative=assessment.decision.rationale, narrative_source="template", degraded=True)
        result["degraded"] = result["decision"]["degraded"] = True
        reply.update(text=card["narrative"], meta={**reply["meta"], "source": "template", "degraded": True})
        logger.warning("patient_explanation_save_failed session_id=%s", card["session_id"])
    return result


def _record_transcript(user_id: str, conversation_id: str, card: dict[str, Any],
                       turn_text: str, decision_id: str) -> None:
    """把这一轮写进会话记录，供历史与导出使用。

    助手消息只放结论与第一步，不放整张卡：卡片以版本化 JSON 保存在患者表里，
    会话记录只是让人事后能认出来"这是哪一次"。
    """
    conversations.append_message(
        user_id, conversation_id, "user",
        (turn_text or "（补充回答）")[:500],
        {"kind": "care_request"},
    )
    conversations.append_message(
        user_id, conversation_id, "assistant",
        f"{card['headline']}\n{card['timeframe']}\n{card['destination']}",
        {
            "kind": "care_card",
            "card_id": card["card_id"],
            "decision_id": decision_id,
            "level": card["level"],
            "level_label": LEVEL_LABEL[card["level"]],
        },
    )


def _current_assessment(session_id: str) -> dict[str, Any] | None:
    card = assessments_repo.latest_card(session_id)
    if not card:
        return None
    previous = assessments_repo.previous_referral(session_id)
    if previous and more_urgent(card["level"], previous["level"]) != card["level"]:
        return None
    decision = assessments_repo.get_decision(session_id, card["decision_id"])
    if not decision:
        return None
    return {"decision": decision, "card": card,
            "questions": card["missing"], "facts": assessments_repo.list_facts(session_id), "degraded": card["degraded"]}
