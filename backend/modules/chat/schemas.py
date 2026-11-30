"""患者接口的请求结构。

只做字段与基本长度校验；业务判断（眼别、分级、放行条件）在 service 与规则层。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

MAX_TEXT = 4000
VALID_ANSWERS = ("yes", "no", "unknown")
# 附件 ID 由 files 模块生成（secrets.token_hex(16)[:20]），这里放宽到 40 留有余量。
AttachmentId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class SessionRequest(BaseModel):
    title: str = Field(default="新的眼部问询", min_length=1, max_length=60)
    guest_key: str | None = Field(default=None, min_length=16, max_length=128)


class MaterialLocation(BaseModel):
    material_id: str = Field(min_length=1, max_length=128)
    line: int = Field(ge=1, le=4000)


class MaterialCheck(MaterialLocation):
    status: Literal["correct", "uncertain", "corrected"]
    corrected_text: str = Field(default="", max_length=400)

    @model_validator(mode="after")
    def _check_correction(self) -> "MaterialCheck":
        self.corrected_text = self.corrected_text.strip()
        if self.status == "corrected":
            if not self.corrected_text or len(self.corrected_text.splitlines()) != 1:
                raise ValueError("更正时请填写核对后的单行原文")
        elif self.corrected_text:
            raise ValueError("请仅在更正时填写原文")
        return self


class MaterialComparison(BaseModel):
    first: MaterialLocation
    second: MaterialLocation
    confirmed_comparable: Literal[True]


class MessageRequest(BaseModel):
    """连续对话拒绝超长输入，避免尾部的危险表达被静默截断。"""

    client_message_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    text: str = Field(default="", max_length=MAX_TEXT)
    answers: dict[str, Literal["yes", "no", "unknown"]] = Field(default_factory=dict)
    flags: list[str] = Field(default_factory=list, max_length=8)
    finish_assessment: bool = False
    material_text: str = Field(default="", max_length=MAX_TEXT)
    material_checks: list[MaterialCheck] = Field(default_factory=list, max_length=50)
    material_comparison: MaterialComparison | None = None
    reply_to: str | None = Field(default=None, max_length=128)
    quote_message_id: str | None = Field(default=None, max_length=128)
    corrects_message_id: str | None = Field(default=None, max_length=128)
    attachment_ids: list[AttachmentId] = Field(default_factory=list, max_length=20)

    @field_validator("attachment_ids")
    @classmethod
    def _dedupe_attachments(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _single_reference(self) -> "MessageRequest":
        used = [value for value in (self.reply_to, self.quote_message_id,
                                    self.corrects_message_id) if value]
        if len(used) > 1:
            raise ValueError("引用、更正和追问答复只能使用一种")
        return self

    @field_validator("text", "material_text")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("answers")
    @classmethod
    def _known_questions(cls, value: dict[str, str]) -> dict[str, str]:
        from modules.chat.utils.signals import SCREEN_KEYS

        if any(key not in SCREEN_KEYS for key in value):
            raise ValueError("回答包含未知的问题")
        return value

    @field_validator("flags")
    @classmethod
    def _emergency_options(cls, value: list[str]) -> list[str]:
        from modules.chat.utils.safety_rules import EMERGENCY_GUIDE

        allowed = {item["flag"] for item in EMERGENCY_GUIDE}
        if not set(value) <= allowed:
            raise ValueError("包含未知的急症选项")
        return sorted(set(value))


def _clean_answers(value: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, answer in (value or {}).items():
        text = str(answer or "").strip().lower()
        if text in VALID_ANSWERS:
            cleaned[str(key)] = text
    return cleaned


class IntakeRequest(BaseModel):
    """开始一次问询。可以只给文字、只选急症选项，或只粘贴检查单文字。"""

    text: str = ""
    answers: dict[str, str] = Field(default_factory=dict)
    flags: list[str] = Field(default_factory=list)
    material_text: str = ""
    guest_key: str | None = Field(default=None, max_length=128)

    @field_validator("text")
    @classmethod
    def _limit_text(cls, value: str) -> str:
        return (value or "").strip()[:MAX_TEXT]

    @field_validator("material_text")
    @classmethod
    def _limit_material(cls, value: str) -> str:
        return (value or "").strip()[:MAX_TEXT]

    @field_validator("answers")
    @classmethod
    def _answers(cls, value: dict[str, str]) -> dict[str, str]:
        return _clean_answers(value)

    @field_validator("flags")
    @classmethod
    def _flags(cls, value: list[str]) -> list[str]:
        allowed = {str(item)[:40] for item in value or [] if item}
        return sorted(allowed)


class ContinueRequest(BaseModel):
    """追问回答或复评：补充文字、结构化回答，或两者都给。"""

    text: str = ""
    answers: dict[str, str] = Field(default_factory=dict)

    @field_validator("text")
    @classmethod
    def _limit_text(cls, value: str) -> str:
        return (value or "").strip()[:MAX_TEXT]

    @field_validator("answers")
    @classmethod
    def _answers(cls, value: dict[str, str]) -> dict[str, str]:
        return _clean_answers(value)


class MaterialRequest(BaseModel):
    """粘贴检查单/门诊记录文字。原文整段保留，不改写。"""

    text: str
    kind: str = "report_text"

    @field_validator("text")
    @classmethod
    def _limit_text(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("请粘贴检查单或门诊记录的文字")
        return text[:MAX_TEXT]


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
