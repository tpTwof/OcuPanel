"""分级：把信号与已发布规则对照，得出 `CareDecision`。

顺序就是这个文件的全部逻辑，不用再猜别的层做了什么：

1. 命中急症规则 → 立即就医；
2. 命中加急规则 → 尽快就医；
3. 有用药/自行判断类诉求 → 至少"预约或按计划复查"，不给自护；
4. 命中自护规则（危险问题已逐条否认）→ 可短期自护并观察；
5. 命中复查规则 → 预约或按计划复查；
6. 其余 → 暂无法判断，只追问会改变行动的关键信息，同时给保守指引。

分级只由代码算。模型、检索和资料上传都在这个函数之外，它们没有入口把
`emergency` 或 `urgent` 降下来。
"""

from __future__ import annotations

from typing import Iterable, Sequence

from modules.chat.chat_rules import safety_rules as rules
from modules.chat.chat_rules.models import CareDecision, CareLevel, MissingFact, RuleRef
from modules.chat.chat_rules.signals import Extracted, pending_questions

# 眼别冲突时固定追问项。不核对清楚就不把两边的数值归到同一只眼。
LATERALITY_CONFLICT = MissingFact(
    key="laterality_conflict",
    question="眼别记录对不上。请核对哪只眼不舒服，以及原件标的是哪只眼。",
    why="眼别没核对清楚之前，不能把两边的数值放在同一只眼上，也不能据此判断哪只眼有问题。",
)

GENERIC_QUESTION = MissingFact(
    key="detail",
    question="能不能再具体说一下是哪里不舒服、从什么时候开始的？",
    why="没有可以对照的症状描述时，只能给保守的就医方向。",
)

ALLOWED_ACTIONS: dict[str, tuple[str, ...]] = {
    "emergency": ("emergency_visit", "record_onset"),
    "urgent": ("urgent_visit", "record_symptoms"),
    "routine": ("booking", "record_plan"),
    "self_care": ("self_care", "observe", "reassess"),
    "undetermined": ("answer_questions", "conservative_referral"),
}

UNDETERMINED_RATIONALE = (
    "现有信息还不足以判断紧急程度。下面的问题只问会改变下一步的那些；"
    "在补充信息之前，先按保守方式处理。"
)


def _match(rule_set: Iterable[rules.SafetyRule], active: set[str]) -> list[rules.SafetyRule]:
    return [rule for rule in rule_set if rule.matches(active)]


def _refs(matched: Sequence[rules.SafetyRule]) -> tuple[RuleRef, ...]:
    return tuple(
        RuleRef(rule_id=rule.rule_id, version=rule.version, title=rule.title)
        for rule in matched
    )


def _missing_for(
    level: CareLevel, extracted: Extracted, conflict: bool, limit: int,
) -> tuple[MissingFact, ...]:
    """缺失项：只列会改变行动的信息。

    急症卡不问问题——先把行动给出去；加急卡最多问两个；其余按上限问。
    """
    items: list[MissingFact] = []
    limit = min(limit, 3)
    if level == "emergency":
        return ()
    elif level == "urgent":
        budget = min(2, limit)
    else:
        budget = limit
    if conflict:
        items.append(LATERALITY_CONFLICT)
    remaining = max(budget - len(items), 0)
    for question in pending_questions(extracted, limit=remaining):
        items.append(MissingFact(
            key=question["key"], question=question["question"], why=question["why"],
        ))
    if not items and level == "undetermined":
        items.append(GENERIC_QUESTION)
    return tuple(items[: max(budget, 1)])


def decide(
    extracted: Extracted,
    *,
    generated_at: str,
    input_version: int = 0,
    max_questions: int = 3,
    degraded: bool = False,
) -> CareDecision:
    """算出当前分级。

    `degraded` 只影响交付方式（是否用了模板），不影响级别本身。
    """
    active = set(extracted.active)
    if extracted.low_risk_confirmed:
        active.add("low_risk_confirmed")
    if extracted.describes_family:
        active.add("family_subject")

    advisories = _match(rules.ADVISORY_RULES, active)
    emergency = _match(rules.EMERGENCY_RULES, active)
    urgent = _match(rules.URGENT_RULES, active)
    self_care = _match(rules.SELF_CARE_RULES, active)
    routine = _match(rules.ROUTINE_RULES, active)

    if emergency:
        level: CareLevel = "emergency"
        matched: list[rules.SafetyRule] = emergency
    elif urgent:
        level = "urgent"
        matched = urgent
    elif advisories:
        # 用药调整、结果解读这类诉求必须落到线下确认，不能因为症状很轻就自护。
        level = "routine"
        matched = routine + advisories
    elif self_care:
        level = "self_care"
        matched = self_care
    elif routine:
        level = "routine"
        matched = routine + advisories
    else:
        level = "undetermined"
        matched = []

    # 眼别冲突：不让"可自护"成立，急症和加急的级别保持不变。
    if extracted.laterality_conflict and level == "self_care":
        level = "undetermined"
        matched = []

    if level == "emergency":
        rationale = matched[0].explanation
    elif level == "undetermined":
        rationale = UNDETERMINED_RATIONALE
    else:
        rationale = matched[0].explanation if matched else UNDETERMINED_RATIONALE

    return CareDecision(
        level=level,
        fact_ids=(),
        rules=_refs(matched),
        missing=_missing_for(level, extracted, extracted.laterality_conflict, max_questions),
        allowed_actions=ALLOWED_ACTIONS[level],
        rationale=rationale,
        generated_at=generated_at,
        input_version=input_version,
        rule_version=rules.RULE_VERSION,
        advisories=_refs([rule for rule in advisories if rule not in matched]),
        degraded=degraded,
    )
