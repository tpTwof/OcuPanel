"""患者接口的请求结构。

只做字段与基本长度校验；业务判断（眼别、分级、放行条件）在 service 与规则层。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

MAX_TEXT = 4000
VALID_ANSWERS = ("yes", "no", "unknown")
# 附件 ID 由 files 模块生成（secrets.token_hex(16)[:20]），这里放宽到 40 留有余量。
AttachmentId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class SessionRequest(BaseModel):
    title: str = Field(default="新的眼部问询", min_length=1, max_length=60)


class AdviceReply(BaseModel):
    urgency: str
    next_steps: str
    self_care: list[str]
    escalation: list[str]
    known_and_missing: str = Field(min_length=1, max_length=3000)

    def as_text(self) -> str:
        return "\n\n".join(
            f"{heading}\n{value}" for heading, value in zip(
                ("紧急程度", "现在做什么及最晚何时", "可做的自护", "何时升级", "已知情况与缺项"),
                (self.urgency, self.next_steps, "\n".join(self.self_care) or "暂无适用的自护建议",
                 "\n".join(self.escalation) or "暂无可确认的升级条件", self.known_and_missing),
                strict=True,
            )
        )


class ChatReply(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    question: str | None = Field(default=None, max_length=400)
    symptoms: str = Field(default="", max_length=4000, description="本轮明确陈述的症状原话")


class MessageRequest(BaseModel):
    """连续对话拒绝超长输入，避免尾部的危险表达被静默截断。"""

    model_config = ConfigDict(extra="forbid")

    client_message_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    text: str = Field(default="", max_length=MAX_TEXT)
    answers: dict[str, Literal["yes", "no", "unknown"]] = Field(default_factory=dict)
    flags: list[str] = Field(default_factory=list, max_length=8)
    finish_assessment: bool = False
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

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("answers")
    @classmethod
    def _known_questions(cls, value: dict[str, str]) -> dict[str, str]:
        from modules.chat.chat_rules.signals import SCREEN_KEYS

        if any(key not in SCREEN_KEYS for key in value):
            raise ValueError("回答包含未知的问题")
        return value

    @field_validator("flags")
    @classmethod
    def _emergency_options(cls, value: list[str]) -> list[str]:
        from modules.chat.chat_rules.safety_rules import EMERGENCY_GUIDE

        allowed = {item["flag"] for item in EMERGENCY_GUIDE}
        if not set(value) <= allowed:
            raise ValueError("包含未知的急症选项")
        return sorted(set(value))
