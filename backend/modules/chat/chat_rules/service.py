"""根据本地规则生成评估并保存可回溯的决定和行动卡。"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from time import perf_counter
from typing import Any

from core import config, db
from modules.chat import repository as sessions_repo
from modules.chat.chat_rules import repository as assessments_repo
from modules.chat.chat_rules import safety_rules as rules, signals, triage
from modules.chat.chat_rules.models import ActionCard, CareDecision, LEVEL_LABEL, RuleRef, more_urgent
from modules.chat.chat_rules.safety_rules import RULE_VERSION

from modules.chat.models import AI_DISCLOSURE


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


def _decide(extracted: signals.Extracted, version: int) -> CareDecision:
    decision = triage.decide(
        extracted,
        generated_at=_now_iso(),
        input_version=version,
        max_questions=config.PATIENT_MAX_QUESTIONS,
    )
    return decision


def evaluate(session_id: str, text: str, answers: dict[str, str], flags: list[str]) -> dict[str, Any]:
    """评估本轮候选输入。会话状态只在在线回复校验通过后写入。"""
    data = assessments_repo.merge_input(
        assessments_repo.load_input(session_id), text=text, answers=answers, flags=flags,
    )
    extracted = signals.extract(data["complaint"], data["answers"], data["flags"])
    decision = _retain_referral(session_id, _decide(extracted, 0), extracted)
    fields = _action_fields(decision)
    can_self_care = decision.level == "self_care"
    immediate_steps = fields["self_actions"] if not can_self_care else []
    return {
        "urgency": LEVEL_LABEL[decision.level],
        "next_steps": "\n".join(filter(None, (fields["destination"], fields["timeframe"], *immediate_steps))),
        "self_care": fields["self_actions"] if can_self_care else [],
        "escalation": fields["escalation"],
        "level": decision.level,
        "missing": [item.to_dict() for item in decision.missing],
        "rules": [ref.to_dict() for ref in decision.rules],
        "rules_version": RULE_VERSION,
        "laterality_conflict": extracted.laterality_conflict,
    }


def _action_fields(decision: CareDecision) -> dict[str, Any]:
    matched = [rules.RULES_BY_ID[ref.rule_id] for ref in decision.rules]
    if not matched:
        return {
            "headline": LEVEL_LABEL[decision.level],
            "timeframe": rules.UNDETERMINED_TIMEFRAME,
            "timeframe_source": rules.UNDETERMINED_SOURCE,
            "destination": rules.UNDETERMINED_DESTINATION,
            "self_actions": list(rules.CONSERVATIVE_ACTIONS),
            "escalation": list(rules.CONSERVATIVE_ESCALATION),
        }
    primary = matched[0]
    advisories = [rules.RULES_BY_ID[ref.rule_id] for ref in decision.advisories]
    return {
        "headline": primary.title,
        "timeframe": primary.timeframe,
        "timeframe_source": primary.timeframe_source,
        "destination": primary.destination,
        "self_actions": list(dict.fromkeys(action for rule in [primary, *advisories]
                                          for action in rule.self_actions))[:5],
        "escalation": list(dict.fromkeys(item for rule in [*matched, *advisories]
                                         for item in rule.escalation))[:5],
    }


def save_evaluation(session_id: str) -> dict[str, Any]:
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
    decision = _decide(extracted, version)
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
    payload = ActionCard(
        card_id=card_id, session_id=session_id, version=version, level=decision.level,
        basis=(), missing=decision.missing, sources=(), rules=decision.rules, narrative="",
        narrative_source="rules", degraded=False, generated_at=decision.generated_at,
        input_version=decision.input_version, **_action_fields(decision),
    ).to_dict()

    decision_id = assessments_repo.add_decision(
        session_id, decision.to_dict(), level=decision.level, input_version=decision.input_version,
    )
    payload["decision_id"] = decision_id
    assessments_repo.add_card(session_id, decision_id, card_id, version, payload)
    logger.info("patient_card session_id=%s level=%s rule_version=%s duration_ms=%.0f",
                session_id, decision.level, RULE_VERSION, (perf_counter() - started) * 1000)

    return {
        "session": sessions_repo.get_session(session_id),
        "decision": {"decision_id": decision_id, **decision.to_dict()},
        "card": payload,
        "questions": [item.to_dict() for item in decision.missing],
        "facts": facts,
        "degraded": False,
        "disclosure": AI_DISCLOSURE,
    }
