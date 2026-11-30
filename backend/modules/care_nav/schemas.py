"""就医导航契约：逐字段对应 docs/业务拓展/就医导航接口.md。

响应模型刻意不含 level / window / decision / score / distance 一类字段。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

VerificationState = Literal["verified", "pending_review", "expired", "withdrawn"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CityCount(BaseModel):
    city: str
    hospital_count: int


class Cities(BaseModel):
    cities: list[CityCount]
    source_label: str
    updated_at: str
    rule_version: str


class CampusSummary(BaseModel):
    campus_id: str
    hospital_name: str
    campus_name: str
    city: str
    address: str | None
    verification_state: Literal["verified", "pending_review", "withdrawn"]


class CampusSearch(BaseModel):
    items: list[CampusSummary]
    total: int
    updated_at: str
    notice: str


class FactField(BaseModel):
    key: str
    label: str
    value: str | None
    source_label: str
    verified_at: str
    valid_until: str | None
    verification_state: VerificationState
    pending_text: str | None


class OfficialLink(BaseModel):
    label: str
    link_kind: Literal["booking", "notice", "contact"]
    target_org: str
    url: str
    applies_to: str
    verified_at: str
    valid_until: str | None
    verification_state: VerificationState


class Phone(BaseModel):
    label: str
    phone_kind: Literal["campus", "general"]
    number: str | None
    source_label: str
    verification_state: VerificationState


class Accessibility(BaseModel):
    label: str
    detail: str | None
    source_label: str
    verification_state: VerificationState


class CampusDetail(BaseModel):
    campus_id: str
    hospital_name: str
    campus_name: str
    city: str
    status: Literal["active", "withdrawn"]
    fields: list[FactField]
    official_links: list[OfficialLink]
    phones: list[Phone]
    accessibility: list[Accessibility]
    maintainer_label: str
    review_due_at: str
    data_updated_at: str
    disclaimer: str
    emergency_note: str
    notice: str


class CorrectionCreate(Input):
    campus_id: str
    field_key: str
    suggested_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    source_url: Annotated[str, StringConstraints(max_length=500)] | None = None


class Correction(BaseModel):
    correction_id: str
    campus_id: str
    field_key: str
    state: Literal["submitted"]
    accepted_at: str
    review_due_at: str
    notice: str


class CorrectionPage(BaseModel):
    """仅维护人可见的待核实内容，不对外暴露。"""

    correction_id: str
    campus_id: str
    field_key: str
    suggested_text: str
    source_url: str | None
    state: str
    accepted_at: str


CorrectionList = Annotated[list[CorrectionPage], Field(max_length=200)]
