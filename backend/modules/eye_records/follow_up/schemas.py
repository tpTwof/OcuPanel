from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator

PlanId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
PlanShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
QuoteText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]

PlanStatus = Literal["draft", "active", "paused", "completed", "revoked"]
MilestoneStatus = Literal["pending", "done", "skipped", "superseded"]
VisitType = Literal["screening", "eye_clinic", "optometry"]
SourceKind = Literal["school", "clinic", "other"]
BasisKind = Literal["advice", "rule", "parent"]


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Consent(PlanInput):
    role: Literal["guardian"]
    notice_version: str
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("建计划前须确认监护人同意")
        return value


class AdviceIn(PlanInput):
    exam_id: PlanId
    quote: QuoteText
    written_on: date | None = None
    source: SourceKind = "clinic"


class BasisIn(PlanInput):
    exam_ids: Annotated[list[PlanId], Field(min_length=1, max_length=5)]
    advice: Annotated[list[AdviceIn], Field(max_length=5)] = Field(default_factory=list)
    template_key: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    parent_note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None

    @model_validator(mode="after")
    def advice_belongs_to_basis(self) -> "BasisIn":
        allowed = set(self.exam_ids)
        if any(item.exam_id not in allowed for item in self.advice):
            raise ValueError("医嘱须引用本次选中的检查记录")
        return self


class CreatePlan(PlanInput):
    request_id: PlanId
    consent: Consent
    basis: BasisIn


class BringItem(PlanInput):
    kind: Literal["exam", "text"]
    exam_id: PlanId | None = None
    text: str | None = None

    @model_validator(mode="after")
    def require_payload(self) -> "BringItem":
        if self.kind == "exam" and self.exam_id is None:
            raise ValueError("exam 类型须带 exam_id")
        if self.kind == "text" and not (self.text or "").strip():
            raise ValueError("text 类型须带内容")
        return self


class WatchItem(BaseModel):
    code: str
    text: str


class MilestoneOut(BaseModel):
    id: str
    seq: int
    due_start: date | None
    due_end: date | None
    date_note: str | None
    visit_type: VisitType
    bring: list[BringItem]
    ask: list[str]
    watch: list[WatchItem]
    basis_kind: BasisKind
    basis_ref: str
    status: MilestoneStatus
    confirmed: bool
    done_exam_id: str | None = None
    done_on: date | None = None
    outside_window: bool = False
    basis_missing: bool = False


class BasisOut(BaseModel):
    exam_ids: list[str]
    advice: list[AdviceIn]
    template_key: str
    parent_note: str | None = None
    conflict: str | None = None


class PlanOut(BaseModel):
    id: str
    child_id: str
    status: PlanStatus
    revision: int
    rule_version: str
    emergency_rule_version: str
    consent_version: str
    basis: BasisOut
    milestones: list[MilestoneOut]
    activated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    notices: list[str] = Field(default_factory=list)
    warning: str | None = None
    suggest_replan: bool = False


class NextDue(BaseModel):
    milestone_id: str
    due_start: date | None = None
    due_end: date | None = None


class PlanSummary(BaseModel):
    id: str
    status: PlanStatus
    revision: int
    rule_version: str
    next_due: NextDue | None = None
    updated_at: datetime


class PlanListOut(BaseModel):
    items: list[PlanSummary]


class MilestonePatch(PlanInput):
    id: PlanId
    due_start: date | None = None
    due_end: date | None = None
    confirmed: bool | None = None
    bring: Annotated[list[BringItem], Field(max_length=5)] | None = None
    ask: Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]], Field(max_length=3)] | None = None


class PatchPlan(PlanInput):
    expected_revision: Annotated[int, Field(ge=1)]
    action: Literal["activate", "adjust", "pause", "resume", "complete_plan"]
    milestones: Annotated[list[MilestonePatch], Field(max_length=6)] | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None


class CompleteMilestone(PlanInput):
    exam_id: PlanId
    completed_on: date


class SkipMilestone(PlanInput):
    reason: Literal["already_checked", "no_time", "cost", "moved", "other"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None

    @model_validator(mode="after")
    def note_for_other(self) -> "SkipMilestone":
        if self.reason == "other" and not self.note:
            raise ValueError("选择其他原因时请补充一句说明")
        return self


class Replan(PlanInput):
    request_id: PlanId
    exam_ids: Annotated[list[PlanId], Field(min_length=1, max_length=5)]
    advice: Annotated[list[AdviceIn], Field(max_length=5)] = Field(default_factory=list)
    supersede_remaining: bool = True

    @model_validator(mode="after")
    def advice_belongs_to_basis(self) -> "Replan":
        allowed = set(self.exam_ids)
        if any(item.exam_id not in allowed for item in self.advice):
            raise ValueError("医嘱须引用本次选中的检查记录")
        return self


class PrintRequest(PlanInput):
    milestone_ids: Annotated[list[PlanId], Field(max_length=6)] | None = None


class PrintOut(BaseModel):
    child_nickname: str
    generated_at: datetime
    rule_version: str
    emergency_rule_version: str
    milestones: list[MilestoneOut]
    notices: list[str]


class ReminderOut(BaseModel):
    plan_id: str
    child_id: str
    child_nickname: str
    milestone_id: str
    due_start: date | None = None
    due_end: date | None = None
    visit_type: VisitType
    state: Literal["upcoming", "due", "overdue"]


class ReminderListOut(BaseModel):
    items: list[ReminderOut]
    overdue_count: int


class AvailabilityOut(BaseModel):
    collection_enabled: bool
    rule_version: str
    emergency_rule_version: str


class RuleTemplateOut(BaseModel):
    key: str
    label: str
    applies: dict
    window: dict
    visit_type: VisitType


class RulesOut(BaseModel):
    rule_version: str
    emergency_rule_version: str
    templates: list[RuleTemplateOut]
    emergency_signals: list[str]
    watch_items: list[dict[str, str]]
    watch_verdicts: dict[str, str]
