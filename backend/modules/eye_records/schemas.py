from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
SourceText = Annotated[str, StringConstraints(min_length=1, max_length=4000)]
ObjectId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
Project = Literal["acuity", "refraction", "axial_length"]
Eye = Literal["right", "left"]
Source = Literal["school", "clinic", "other"]
Review = Literal["confirmed", "pending", "laterality_conflict"]
MissingCode = Literal[
    "date_pending",
    "unit_missing",
    "method_missing",
    "eye_missing",
    "review_pending",
    "laterality_conflict",
]

# 改这些字段而未同时提交 review 时，review 自动回落为 pending（增量需求 US-1 第 5 条）。
REVIEW_TRIGGER_FIELDS = ("eyes", "exam_date", "unit", "method", "correction", "cycloplegia", "source")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateChild(Input):
    request_id: ObjectId
    nickname: Annotated[ShortText, Field(max_length=24)]
    guardian_consent: StrictBool

    @field_validator("guardian_consent")
    @classmethod
    def require_consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("建册前须确认监护人同意")
        return value


class EyeValues(Input):
    value: ShortText | None = None
    sphere: ShortText | None = None
    cylinder: ShortText | None = None
    axis: ShortText | None = None


class ExamFields(Input):
    project: Project
    source: Source
    source_name: ShortText | None = None
    exam_date: date | None = None
    source_text: SourceText
    review: Review
    unit: ShortText | None = None
    method: ShortText | None = None
    correction: Literal["uncorrected", "corrected"] | None = None
    cycloplegia: Literal["yes", "no"] | None = None
    eyes: dict[Eye, EyeValues] = Field(default_factory=dict)

    @field_validator("source_text")
    @classmethod
    def require_source_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请输入检查单原文摘录")
        return value

    @model_validator(mode="after")
    def validate_measurements(self) -> Self:
        if self.review == "laterality_conflict" and self.eyes:
            raise ValueError("眼别冲突时请只保留检查单原文")
        if self.correction and self.project != "acuity":
            raise ValueError("矫正状态仅适用于视力记录")
        if self.cycloplegia and self.project != "refraction":
            raise ValueError("散瞳情况仅适用于屈光记录")
        for values in self.eyes.values():
            fields = set(values.model_dump(exclude_none=True))
            allowed = {"sphere", "cylinder", "axis"} if self.project == "refraction" else {"value"}
            if not fields or not fields <= allowed:
                raise ValueError("请填写所选检查项目对应的逐眼数值")
        return self


class CreateExam(ExamFields):
    request_id: ObjectId


class ExamPatch(Input):
    """部分更新一条检查记录。

    只提交需要改的键，未提交的键保持库中原值。`expected_revision` 必填，
    与库中 `revision` 不一致时返回 409；`project` 只允许提交与库中相同的值。
    """

    expected_revision: Annotated[int, Field(ge=1)]
    project: Project | None = None
    source: Source | None = None
    source_name: ShortText | None = None
    exam_date: date | None = None
    # 长度在请求体层面校验；空值/全空白由 service 判为 422「请输入检查单原文摘录」，
    # 避免原文被空值覆盖。这里不 strip，原文的空白与换行要原样保留。
    source_text: Annotated[str, StringConstraints(max_length=4000)] | None = None
    review: Review | None = None
    unit: ShortText | None = None
    method: ShortText | None = None
    correction: Literal["uncorrected", "corrected"] | None = None
    cycloplegia: Literal["yes", "no"] | None = None
    eyes: dict[Eye, EyeValues] | None = None


class Exam(ExamFields):
    id: ObjectId
    created_at: float
    # updated_at / revision 由 repository 常量填充；带默认值是为了让任何旧式
    # 关键字构造（跨模块复用 Exam 时）不会因为少传一个键而抛 ValidationError。
    updated_at: float = 0.0
    revision: int = 1


class Child(BaseModel):
    id: ObjectId
    nickname: str
    # 建册前同意的版本与时刻：家长可查证自己同意的是哪一版、何时同意。
    consent_version: str | None = None
    consent_at: float | None = None


class ChildRecords(Child):
    records: list[Exam]


class RecordSelection(Input):
    record_ids: Annotated[list[ObjectId], Field(min_length=1, max_length=100)]


class SummaryRequest(Input):
    record_ids: Annotated[list[ObjectId], Field(min_length=1, max_length=100)]
    # 逐字保留；长度按原始字符数校验，不 strip 后计数。不落库。
    question: Annotated[str, StringConstraints(max_length=300)] | None = None


class MissingItem(BaseModel):
    """摘要的一条缺项：由记录本身推导，只读不写。"""

    exam_id: ObjectId
    code: MissingCode


class SummaryOut(BaseModel):
    child: Child
    generated_at: float
    records: list[Exam]
    missing: list[MissingItem]
    question: str | None = None


class LatestExam(BaseModel):
    """总览里的「最近一次检查」：只给日期、项目与来源，不给机构名与数值。"""

    exam_date: date
    project: Project
    source: Source


class ChildOverview(BaseModel):
    id: ObjectId
    nickname: str
    record_count: int
    latest_exam: LatestExam | None = None
    pending_count: int
    last_updated_at: float | None = None

# ---------------------------------------------------------------------------
# 儿童视力随访计划（原 modules/child_vision/schemas.py）
# ---------------------------------------------------------------------------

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

# ---------------------------------------------------------------------------
# 眼健康档案（原 modules/eye_records/archive_schemas.py）
# ---------------------------------------------------------------------------

import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, StringConstraints, field_validator


ArchiveProject = Literal[Project, "eye_pressure", "other"]
Metric = Literal["value", "sphere", "cylinder", "axis"]
DateStatus = Literal["dated", "pending"]
TIME = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
LINE = Annotated[StrictInt, Field(ge=1)]
REVISION = Annotated[StrictInt, Field(ge=1)]
ORDERED_EYES = ("right", "left")
ORDERED_METRICS = ("value", "sphere", "cylinder", "axis")
ABSENT = frozenset({"", "未注明", "未填", "未载明", "未记录", "不详", "—", "-", "/", "／"})


def source_lines(text: str) -> list[str]:
    return re.split(r"\r\n|\n|\r", text)


class Availability(Input):
    collection_enabled: bool
    child_collection_enabled: bool
    consent_version: str


class Member(Input):
    id: str
    kind: Literal["self", "child"]
    nickname: str
    consent_version: str | None = None
    consent_at: datetime | None = None


class Members(Input):
    items: list[Member]


class MemberResult(Input):
    member: Member


class EnableSelf(Input):
    nickname: Annotated[ShortText, Field(max_length=24)]
    consent: StrictBool
    consent_version: ShortText

    @field_validator("consent")
    @classmethod
    def confirm_consent(cls, consent: bool) -> bool:
        if not consent:
            raise ValueError("请先确认本人资料收集同意")
        return consent


class RecordSource(Input):
    type: Source
    name: ShortText | None = None
    entry_mode: Literal["manual", "paste", "legacy"]
    text: SourceText

    @field_validator("text")
    @classmethod
    def require_text(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("请输入检查单原文或个人抄录")
        return text


class Measurement(Input):
    eye: Eye
    metric: Metric
    raw_value: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    unit: ShortText | None = None
    source_line: LINE | None = None

    @field_validator("raw_value")
    @classmethod
    def require_value(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("原值不能全为空白")
        return value


class RecordData(Input):
    project: ArchiveProject
    project_label: ShortText | None = None
    exam_date: date | None = None
    exam_time: TIME | None = None
    source: RecordSource
    review: Review
    method: ShortText | None = None
    unit_note: ShortText | None = None
    correction: Literal["uncorrected", "corrected"] | None = None
    cycloplegia: Literal["yes", "no"] | None = None
    measurements: Annotated[list[Measurement], Field(max_length=6)]

    @field_validator("exam_date", mode="before")
    @classmethod
    def require_iso_date(cls, value: object) -> object:
        if isinstance(value, date) or value is None:
            return value
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("检查日期须使用 YYYY-MM-DD")
        return value


class SourceInput(RecordSource):
    entry_mode: Literal["manual", "paste"]


class RecordInput(RecordData):
    source: SourceInput


class CreateRecord(Input):
    request_id: ObjectId
    data: RecordInput


class CorrectRecord(CreateRecord):
    expected_revision: REVISION


class Revision(Input):
    revision: int
    updated_at: datetime
    data: RecordData


class Record(Revision):
    id: ObjectId
    created_at: datetime


class RecordResult(Input):
    record: Record


class RecordDetail(RecordResult):
    history: list[Revision]


class TimelineItem(Input):
    id: ObjectId
    revision: int
    project: ArchiveProject
    project_label: str | None
    exam_date: date | None
    created_at: datetime
    source_type: Source
    source_name: str | None
    review: Review


class Timeline(Input):
    items: list[TimelineItem]
    next_cursor: str | None


class CompareSelection(Input):
    record_ids: Annotated[list[ObjectId], Field(min_length=2, max_length=2)]


class PrintSelection(Input):
    record_ids: Annotated[list[ObjectId], Field(min_length=1, max_length=100)]


class ComparisonPair(Input):
    eye: Eye
    metric: Metric
    comparable: bool
    reasons: list[str]


class Comparison(Input):
    records: list[Record]
    reasons: list[str]
    pairs: list[ComparisonPair]


class PrintData(Input):
    member: Member
    records: list[Record]
