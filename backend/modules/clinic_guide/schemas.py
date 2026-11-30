"""门诊宣教契约：机构侧门店隔离，患者侧匿名只读。

整套模型刻意不含患者姓名、联系方式、问诊原文、检查数值、备注与付费分级字段。
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Scope = Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]], Field(min_length=1, max_length=5)]
StoreName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
ContactPhone = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
ContactLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Revision = Annotated[int, Field(strict=True, ge=1)]
Limit = Annotated[int, Field(ge=1, le=50)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GuideItemDraft(Input):
    key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    source_label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class GuideItem(BaseModel):
    key: str
    question: str
    answer: str
    source_label: str
    verified_at: date
    state: Literal["draft", "published"]


class CreateGuide(Input):
    store_name: StoreName
    campus_scope: Scope
    contact_label: ContactLabel
    contact_phone: ContactPhone


class PatchGuide(Input):
    expected_revision: Revision
    store_name: StoreName | None = None
    campus_scope: Scope | None = None
    contact_label: ContactLabel | None = None
    contact_phone: ContactPhone | None = None
    items: Annotated[list[GuideItemDraft], Field(max_length=5)] | None = None


class PublishGuide(Input):
    expected_revision: Revision
    campus_scope: Scope
    confirmed_date: date
    valid_until: date
    contact_phone: ContactPhone


class WithdrawGuide(Input):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    restore_latest_valid: bool = True


class Guide(BaseModel):
    guide_id: str
    store_id: str
    store_name: str
    status: Literal["draft", "published", "paused", "ended"]
    version: int
    revision: int
    campus_scope: list[str]
    confirmed_date: date | None
    valid_until: date | None
    items: list[GuideItem]
    contact_label: str
    contact_phone: str
    updated_at: str


class WithdrawResult(BaseModel):
    guide_id: str
    store_id: str
    status: Literal["published", "paused", "ended"]
    active_version: int | None
    restored_version: int | None
    withdrawn_version: int
    withdrawn_at: str
    notice: str


class VersionItem(BaseModel):
    version: int
    state: Literal["active", "withdrawn", "expired", "draft"]
    confirmed_date: date | None
    valid_until: date | None
    published_at: str | None
    withdrawn_at: str | None


class VersionList(BaseModel):
    guide_id: str
    items: list[VersionItem]
    total: int
    notice: str


class PublicItem(BaseModel):
    key: str
    question: str
    answer: str
    source_label: str
    verified_at: date


class PrintItem(BaseModel):
    key: str
    text: str


class Contact(BaseModel):
    label: str
    phone: str


class PublicGuide(BaseModel):
    guide_code: str
    store_name: str
    status: Literal["published", "paused", "ended"]
    version: int | None
    campus_scope: list[str]
    confirmed_date: date | None
    valid_until: date | None
    items: list[PublicItem]
    print_items: list[PrintItem]
    contact: Contact
    disclaimer: str
    emergency_note: str
    notice: str


class StatsItem(BaseModel):
    version: int
    result: Literal["view", "print", "official_link_open"]
    count: int
    last_at: str


class Stats(BaseModel):
    store_id: str
    items: list[StatsItem]
    generated_at: str
    notice: str
