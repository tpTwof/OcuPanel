"""患者自助问询的领域类型。

三个对象对应整改方案的最小工程契约：

- `PatientFact`：患者提供或确认过的一条信息，带来源、眼别、时间与确认状态；
- `CareDecision`：当前紧急级别、命中的规则、缺失项与可放行动作；
- `PatientAction` / `ActionCard`：患者实际看到的行动卡，顺序固定，内容由规则给出。

这些类型只描述数据，不做判定。分级在 `triage.py`，内容组装在 `actions.py`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

# ---------------------------------------------------------------------------
# 枚举与中文标签
# ---------------------------------------------------------------------------
CareLevel = Literal["emergency", "urgent", "routine", "self_care", "undetermined"]

# 患者看到的状态文字。紧急度一律用明确文字，不靠颜色或图标传达。
LEVEL_LABEL: dict[str, str] = {
    "emergency": "立即就医",
    "urgent": "尽快就医",
    "routine": "预约或按计划复查",
    "self_care": "可短期自护并观察",
    "undetermined": "暂无法判断",
}

# 数值越大越紧急。用于"模型或补充信息不得降低已触发等级"的比较。
LEVEL_RANK: dict[str, int] = {
    "undetermined": 0,
    "self_care": 1,
    "routine": 2,
    "urgent": 3,
    "emergency": 4,
}

SourceType = Literal["patient_report", "document_quote", "rule", "ai_inference"]
ConfirmStatus = Literal["clear", "needs_confirmation", "missing", "conflict"]
Laterality = Literal["right", "left", "both", "unknown"]

LATERALITY_LABEL: dict[str, str] = {
    "right": "右眼",
    "left": "左眼",
    "both": "双眼",
    "unknown": "眼别未确认",
}

SOURCE_TYPE_LABEL: dict[str, str] = {
    "patient_report": "患者自述",
    "document_quote": "原报告所载内容",
    "rule": "平台规则",
    "ai_inference": "AI 推断",
}

CONFIRM_STATUS_LABEL: dict[str, str] = {
    "clear": "已明确",
    "needs_confirmation": "待确认",
    "missing": "缺失",
    "conflict": "冲突",
}


def more_urgent(left: CareLevel, right: CareLevel) -> CareLevel:
    """取两个级别中更紧急的一个。

    分级只会被"往上抬"：模型推断、资料上传、旧报告都不能把已经触发的紧急程度降下来。
    """
    return left if LEVEL_RANK[left] >= LEVEL_RANK[right] else right


# ---------------------------------------------------------------------------
# 患者事实
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PatientFact:
    """一条影响行动的信息。

    `source_ref` 记录原文位置（第几句、第几个字），`event_time` 与 `laterality`
    在未知时显式写 `unknown`，不用空字符串冒充"没有这项"。
    """

    fact_id: str
    key: str
    value: str
    source_type: SourceType
    source_ref: str
    laterality: Laterality = "unknown"
    event_time: str = "unknown"
    confirm_status: ConfirmStatus = "clear"
    subject: str = "self"
    recorded_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id,
            "key": self.key,
            "value": self.value,
            "source_type": self.source_type,
            "source_type_label": SOURCE_TYPE_LABEL.get(self.source_type, self.source_type),
            "source_ref": self.source_ref,
            "laterality": self.laterality,
            "laterality_label": LATERALITY_LABEL.get(self.laterality, self.laterality),
            "event_time": self.event_time,
            "confirm_status": self.confirm_status,
            "confirm_status_label": CONFIRM_STATUS_LABEL.get(self.confirm_status, self.confirm_status),
            "subject": self.subject,
            "recorded_at": self.recorded_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PatientFact":
        return cls(
            fact_id=data["fact_id"],
            key=data["key"],
            value=data["value"],
            source_type=data.get("source_type", "patient_report"),
            source_ref=data.get("source_ref", ""),
            laterality=data.get("laterality", "unknown"),
            event_time=data.get("event_time", "unknown"),
            confirm_status=data.get("confirm_status", "clear"),
            subject=data.get("subject", "self"),
            recorded_at=data.get("recorded_at", ""),
        )


# ---------------------------------------------------------------------------
# 规则与缺失项
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RuleRef:
    """命中的规则：稳定 ID + 版本，便于回溯"这份行动卡由哪条规则给出"。"""

    rule_id: str
    version: str
    title: str

    def to_dict(self) -> dict[str, str]:
        return {"rule_id": self.rule_id, "version": self.version, "title": self.title}


@dataclass(frozen=True)
class MissingFact:
    """缺失但会改变行动的信息。一轮最多问三个。"""

    key: str
    question: str
    why: str

    def to_dict(self) -> dict[str, str]:
        return {"key": self.key, "question": self.question, "why": self.why}


@dataclass(frozen=True)
class PatientAction:
    """一个可执行动作。

    `timeframe_source` 说明时限从哪来：原文医嘱、已发布规则，或"没有时限，需向机构确认"。
    没有来源的时限不允许生成。
    """

    kind: str
    content: str
    timeframe: str = ""
    timeframe_source: str = ""
    destination: str = ""
    self_care_conditions: tuple[str, ...] = ()
    escalation: tuple[str, ...] = ()
    rule_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "content": self.content,
            "timeframe": self.timeframe,
            "timeframe_source": self.timeframe_source,
            "destination": self.destination,
            "self_care_conditions": list(self.self_care_conditions),
            "escalation": list(self.escalation),
            "rule_ids": list(self.rule_ids),
        }


@dataclass(frozen=True)
class CareDecision:
    """分级结论。由代码计算，模型无权修改。"""

    level: CareLevel
    fact_ids: tuple[str, ...]
    rules: tuple[RuleRef, ...]
    missing: tuple[MissingFact, ...]
    allowed_actions: tuple[str, ...]
    rationale: str
    generated_at: str
    input_version: int = 0
    advisories: tuple[RuleRef, ...] = ()
    degraded: bool = False
    event_id: str | None = None
    rule_version: str | None = None
    retained_from_decision_id: str | None = None

    @property
    def level_label(self) -> str:
        return LEVEL_LABEL[self.level]

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "level_label": self.level_label,
            "fact_ids": list(self.fact_ids),
            "rules": [rule.to_dict() for rule in self.rules],
            "advisories": [rule.to_dict() for rule in self.advisories],
            "missing": [item.to_dict() for item in self.missing],
            "allowed_actions": list(self.allowed_actions),
            "rationale": self.rationale,
            "generated_at": self.generated_at,
            "input_version": self.input_version,
            "degraded": self.degraded,
            "event_id": self.event_id,
            "rule_version": self.rule_version,
            "retained_from_decision_id": self.retained_from_decision_id,
        }


# ---------------------------------------------------------------------------
# 行动卡
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ActionCard:
    """患者看到的行动卡。

    顺序固定为：紧急程度 → 现在做什么及最晚何时 → 我自己能做什么 →
    什么情况需要升级 → 依据与缺项。`narrative` 只是解释，不承担分级。
    """

    card_id: str
    session_id: str
    version: int
    level: CareLevel
    headline: str
    timeframe: str
    timeframe_source: str
    destination: str
    self_actions: tuple[str, ...]
    escalation: tuple[str, ...]
    basis: tuple[str, ...]
    missing: tuple[MissingFact, ...]
    sources: tuple[dict[str, str], ...]
    rules: tuple[RuleRef, ...]
    narrative: str
    narrative_source: str
    degraded: bool
    generated_at: str
    input_version: int
    actions: tuple[PatientAction, ...] = field(default_factory=tuple)

    @property
    def level_label(self) -> str:
        return LEVEL_LABEL[self.level]

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_id": self.card_id,
            "session_id": self.session_id,
            "version": self.version,
            "level": self.level,
            "level_label": self.level_label,
            "headline": self.headline,
            "timeframe": self.timeframe,
            "timeframe_source": self.timeframe_source,
            "destination": self.destination,
            "self_actions": list(self.self_actions),
            "escalation": list(self.escalation),
            "basis": list(self.basis),
            "missing": [item.to_dict() for item in self.missing],
            "sources": [dict(source) for source in self.sources],
            "rules": [rule.to_dict() for rule in self.rules],
            "narrative": self.narrative,
            "narrative_source": self.narrative_source,
            "degraded": self.degraded,
            "generated_at": self.generated_at,
            "input_version": self.input_version,
            "actions": [action.to_dict() for action in self.actions],
            "ai_generated": True,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ActionCard":
        return cls(
            card_id=data["card_id"],
            session_id=data.get("session_id", ""),
            version=int(data.get("version", 1)),
            level=data["level"],
            headline=data.get("headline", ""),
            timeframe=data.get("timeframe", ""),
            timeframe_source=data.get("timeframe_source", ""),
            destination=data.get("destination", ""),
            self_actions=tuple(data.get("self_actions") or ()),
            escalation=tuple(data.get("escalation") or ()),
            basis=tuple(data.get("basis") or ()),
            missing=tuple(
                MissingFact(key=item["key"], question=item["question"], why=item.get("why", ""))
                for item in data.get("missing") or ()
            ),
            sources=tuple(data.get("sources") or ()),
            rules=tuple(
                RuleRef(rule_id=item["rule_id"], version=item["version"], title=item.get("title", ""))
                for item in data.get("rules") or ()
            ),
            narrative=data.get("narrative", ""),
            narrative_source=data.get("narrative_source", "template"),
            degraded=bool(data.get("degraded")),
            generated_at=data.get("generated_at", ""),
            input_version=int(data.get("input_version", 0)),
            actions=tuple(
                PatientAction(
                    kind=item.get("kind", ""),
                    content=item.get("content", ""),
                    timeframe=item.get("timeframe", ""),
                    timeframe_source=item.get("timeframe_source", ""),
                    destination=item.get("destination", ""),
                    self_care_conditions=tuple(item.get("self_care_conditions") or ()),
                    escalation=tuple(item.get("escalation") or ()),
                    rule_ids=tuple(item.get("rule_ids") or ()),
                )
                for item in data.get("actions") or ()
            ),
        )


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CareSession:
    session_id: str
    conversation_id: str | None
    user_id: str | None
    title: str
    status: str
    created_at: str
    updated_at: str
    last_card_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "title": self.title,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_card_id": self.last_card_id,
        }
