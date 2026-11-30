import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, StringConstraints, field_validator

from ..growth_book.schemas import Eye, Input, ObjectId, Project, Review, ShortText, Source, SourceText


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
