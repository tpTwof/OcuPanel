"""聊天的请求结构。

只做字段与基本长度校验；回复内容全部由模型生成，代码不解析、不比对。
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

MAX_TEXT = 4000
# 附件 ID 由 files 模块生成（secrets.token_hex(16)[:20]），这里放宽到 40 留有余量。
AttachmentId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class SessionRequest(BaseModel):
    title: str = Field(default="新的眼部问询", min_length=1, max_length=60)


class MessageRequest(BaseModel):
    """连续对话拒绝超长输入，避免尾部的危险表达被静默截断。"""

    model_config = ConfigDict(extra="forbid")

    client_message_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    text: str = Field(default="", max_length=MAX_TEXT)
    # 点了「给我建议」。什么都没点就是普通聊天。
    want_advice: bool = False
    quote_message_id: str | None = Field(default=None, max_length=128)
    corrects_message_id: str | None = Field(default=None, max_length=128)
    attachment_ids: list[AttachmentId] = Field(default_factory=list, max_length=20)

    @field_validator("attachment_ids")
    @classmethod
    def _dedupe_attachments(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _single_reference(self) -> "MessageRequest":
        if self.quote_message_id and self.corrects_message_id:
            raise ValueError("引用和更正只能使用一种")
        return self
