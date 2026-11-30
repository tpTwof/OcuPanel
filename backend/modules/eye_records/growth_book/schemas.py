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
