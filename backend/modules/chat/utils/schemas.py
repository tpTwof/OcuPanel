"""Reminder HTTP input."""

from pydantic import BaseModel, Field, field_validator, model_validator


class ReminderRequest(BaseModel):
    """提醒：必须能指出来源（原医嘱原文，或患者自己录入的计划）。"""

    due_text: str
    note: str = ""
    source_kind: str = "original_order"
    source_text: str = ""
    material_id: str | None = Field(default=None, min_length=1, max_length=128)
    material_line: int | None = Field(default=None, ge=1, le=4000)

    @model_validator(mode="after")
    def _linked_source(self) -> "ReminderRequest":
        if self.material_id is not None or self.material_line is not None:
            if not self.material_id or not self.material_line or self.source_kind != "original_order":
                raise ValueError("请同时填写原医嘱的资料 ID 和行号")
        return self

    @field_validator("due_text")
    @classmethod
    def _due(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("请填写原计划上的时间或日期")
        return text[:200]

    @field_validator("source_kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        kind = (value or "original_order").strip()
        if kind not in ("original_order", "patient_plan"):
            raise ValueError("提醒来源只能是原医嘱或患者自己录入的计划")
        return kind

    @field_validator("note", "source_text")
    @classmethod
    def _limit(cls, value: str) -> str:
        return (value or "").strip()[:1000]
