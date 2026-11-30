"""把分级结论组装成患者看到的行动卡。

顺序固定，不允许前端或模型重排：紧急程度 → 现在做什么及最晚何时 →
我自己能做什么 → 什么情况需要升级 → 依据与缺项。

内容全部来自规则与患者自己说过的话；`narrative` 只是解释，模型不在这里新增
任何数字、时限、去向或自护措施。
"""

from __future__ import annotations

from typing import Iterable, Sequence

from modules.chat.utils import safety_rules as rules
from modules.chat.models import (
    ActionCard, CareDecision, LATERALITY_LABEL, PatientAction, LEVEL_LABEL,
)
from modules.chat.utils.signals import Extracted, join_labels

MAX_SELF_ACTIONS = 5


def _dedupe(items: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        text = (item or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return tuple(out)


def _action(rule: rules.SafetyRule) -> PatientAction:
    return PatientAction(
        kind="rule_action",
        content=rule.explanation,
        timeframe=rule.timeframe,
        timeframe_source=rule.timeframe_source,
        destination=rule.destination,
        self_care_conditions=rule.self_actions,
        escalation=rule.escalation,
        rule_ids=(rule.rule_id,),
    )


def _primary(matched: Sequence[rules.SafetyRule]) -> rules.SafetyRule | None:
    return matched[0] if matched else None


def _quote(text: str, limit: int = 60) -> str:
    """把患者原话截成可核对的一小段，不做改写。"""
    compact = " ".join((text or "").split())
    return compact if len(compact) <= limit else compact[:limit] + "…"


def build_card(
    *,
    session_id: str,
    card_id: str,
    version: int,
    decision: CareDecision,
    extracted: Extracted,
    generated_at: str,
    narrative: str | None = None,
    narrative_source: str = "template",
    degraded: bool = False,
) -> ActionCard:
    """组装行动卡。"""
    matched = [rules.RULES_BY_ID[ref.rule_id] for ref in decision.rules if ref.rule_id in rules.RULES_BY_ID]
    primary = _primary(matched)

    if primary is None:
        headline = f"{LEVEL_LABEL[decision.level]}：需要补充信息才能判断"
        timeframe = rules.UNDETERMINED_TIMEFRAME
        timeframe_source = rules.UNDETERMINED_SOURCE
        destination = rules.UNDETERMINED_DESTINATION
        self_actions = rules.CONSERVATIVE_ACTIONS
        escalation = rules.CONSERVATIVE_ESCALATION
        sources: tuple[dict[str, str], ...] = ()
    else:
        headline = f"{LEVEL_LABEL[decision.level]}：{primary.title}"
        timeframe = primary.timeframe
        timeframe_source = primary.timeframe_source
        destination = primary.destination
        actions: list[str] = list(primary.self_actions)
        # 用药与结果解读的诉求即使不是本次主诉，也要出现在"我能做什么"里。
        for ref in decision.advisories:
            advisory = rules.RULES_BY_ID.get(ref.rule_id)
            if advisory:
                actions.extend(advisory.self_actions)
        self_actions = _dedupe(actions)[:MAX_SELF_ACTIONS]
        escalation_items: list[str] = []
        for rule in matched:
            escalation_items.extend(rule.escalation)
        for ref in decision.advisories:
            advisory = rules.RULES_BY_ID.get(ref.rule_id)
            if advisory:
                escalation_items.extend(advisory.escalation)
        escalation = _dedupe(escalation_items)[:MAX_SELF_ACTIONS]
        source_items: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for rule in matched:
            for source in rule.sources:
                url = source.get("url", "")
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    source_items.append(dict(source))
        sources = tuple(source_items)

    # 依据：患者原话、眼别、命中规则、资料与缺项
    basis: list[str] = []
    if extracted.raw_text:
        basis.append(f"你的描述：「{_quote(extracted.raw_text)}」（患者自述）")
    basis.append(
        "就诊对象：" + ("家人（按对方的情况处理，不借用提问者的病历）"
                        if extracted.describes_family else "本人")
    )
    basis.append(f"眼别：{LATERALITY_LABEL.get(extracted.laterality, extracted.laterality)}")
    if extracted.historical:
        basis.append(
            "识别到既往描述（"
            + join_labels(extracted.historical)
            + "），只作为历史，不参与本次分级"
        )
    if extracted.denials:
        basis.append("已明确否认：" + join_labels(extracted.denials))
    for ref in decision.rules:
        basis.append(f"命中规则：{ref.rule_id} {ref.title}（v{ref.version}）")
    if decision.retained_from_decision_id:
        basis.append("沿用本次发作先前症状触发的就医级别，补充信息已另行保存。")
    if extracted.laterality_conflict:
        basis.append("资料与描述的眼别对不上，未合并眼别，也没有据此判断哪只眼有问题")
    if decision.missing:
        basis.append("仍缺：" + "；".join(item.question for item in decision.missing))

    action_objects = tuple(_action(rule) for rule in matched)

    return ActionCard(
        card_id=card_id,
        session_id=session_id,
        version=version,
        level=decision.level,
        headline=headline,
        timeframe=timeframe,
        timeframe_source=timeframe_source,
        destination=destination,
        self_actions=self_actions,
        escalation=escalation,
        basis=tuple(basis),
        missing=decision.missing,
        sources=sources,
        rules=decision.rules,
        narrative=(narrative or decision.rationale).strip(),
        narrative_source=narrative_source,
        degraded=degraded or decision.degraded,
        generated_at=generated_at,
        input_version=decision.input_version,
        actions=action_objects,
    )
