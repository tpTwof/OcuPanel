"""聊天的请求结构。

只做字段与基本长度校验；回复内容全部由模型生成，代码不解析、不比对。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from core import config
from modules.fundus_research.catalog import FundusSkill

# 单条输入上限：留得下粘贴的检查单，仍拒绝超长输入，避免尾部的危险表达被静默截断。
MAX_TEXT = config.CHAT_INPUT_MAX_CHARS
# 附件 ID 由 files 模块生成（secrets.token_hex(16)[:20]），这里放宽到 40 留有余量。
AttachmentId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
AttachmentSkill = Literal["ocr"] | FundusSkill


class SessionRequest(BaseModel):
    title: str = Field(default="新的眼部问询", min_length=1, max_length=60)


class MessageRequest(BaseModel):
    """连续对话拒绝超长输入，避免尾部的危险表达被静默截断。"""

    model_config = ConfigDict(extra="forbid")

    client_message_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    text: str = Field(default="", max_length=MAX_TEXT)
    # /suggest 沿用既有建议流程。
    want_advice: bool = False
    # 中断恢复：长流程从已保存的步骤继续，只在同一消息 ID 上使用。
    resume: bool = False
    skill: AttachmentSkill | None = None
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
        if self.skill and self.want_advice:
            raise ValueError("每条消息只支持一种技能")
        return self
