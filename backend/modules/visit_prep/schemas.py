from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator

ObjectId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Location = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
ItemText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Revision = Annotated[int, Field(strict=True, ge=1)]
Role = Literal["self", "authorized_adult", "guardian"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Appointment(Input):
    date: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
    time: Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")] | None

    @field_validator("date")
    @classmethod
    def valid_date(cls, value: str) -> str:
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ValueError("请输入有效的预约日期") from None
        return value


class Item(Input):
    id: ObjectId
    text: ItemText
    included: StrictBool


class SheetContent(Input):
    title: Title | None
    subject_label: Subject | None
    location: Location | None
    appointment: Appointment | None
    items: Annotated[list[Item], Field(max_length=50)]
    questions: Annotated[list[Question], Field(max_length=3)]

    @model_validator(mode="after")
    def unique_item_ids(self) -> Self:
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("物品标识不能重复")
        return self


class Authorization(Input):
    role: Role
    notice_version: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    confirmed: StrictBool

    @field_validator("confirmed")
    @classmethod
    def require_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("请确认账号保存告知及就诊对象授权")
        return value


class CreateSheet(Input):
    authorization: Authorization
    content: SheetContent


class UpdateSheet(Input):
    expected_revision: Revision
    content: SheetContent


class SheetDetails(BaseModel):
    id: ObjectId
    revision: Revision
    created_at: datetime
    updated_at: datetime
    content: SheetContent


class SheetSummary(BaseModel):
    id: ObjectId
    revision: Revision
    updated_at: datetime
    title: Title | None
    subject_label: Subject | None
    location: Location | None
    appointment: Appointment | None


class SheetPage(BaseModel):
    items: list[SheetSummary]
    next_cursor: str | None
