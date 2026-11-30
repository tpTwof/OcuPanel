"""历史会话搜索、整理及反馈的请求结构。"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, Strict, StringConstraints, field_validator, model_validator

MAX_TAGS = 10
TAG_LENGTH = 20
FEEDBACK_CATEGORIES = ("helpful", "unhelpful", "unclear", "transcription_error")
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TAG_LENGTH)]


class SearchRequest(BaseModel):
    """标题/正文/日期/状态/标签检索。日期转成 epoch 秒，与 updated_at 同口径。"""

    query: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    field: Literal["title", "body"] = "title"
    scope: Literal["active", "archived", "all"] = "active"
    date_from: float | None = Field(default=None, alias="from")
    date_until: float | None = Field(default=None, alias="until")
    pinned: Annotated[bool, Strict()] | None = None
    tag: Tag | None = None
    limit: int = Field(default=30, ge=1, le=100)
    cursor: str | None = None

    @field_validator("date_from", "date_until", mode="before")
    @classmethod
    def _date(cls, value: object) -> float | None:
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            raise ValueError("日期无效")
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("日期无效") from None
        return parsed.timestamp()

    @field_validator("cursor")
    @classmethod
    def _cursor(cls, value: str | None) -> str | None:
        return value or None


class TagsRequest(BaseModel):
    """完整标签列表：精确去重、保留首次顺序，空数组表示清空。"""

    tags: list[Tag] = Field(max_length=MAX_TAGS)

    @model_validator(mode="after")
    def _dedupe(self) -> "TagsRequest":
        self.tags = list(dict.fromkeys(self.tags))
        return self


class BookmarkRequest(BaseModel):
    bookmarked: Annotated[bool, Strict()]


class FeedbackRequest(BaseModel):
    category: Literal["helpful", "unhelpful", "unclear", "transcription_error"] | None


class RenameSessionRequest(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class PinSessionRequest(BaseModel):
    """置顶开关：只有布尔值，缺省或类型不对由 FastAPI 返回 422。"""

    pinned: bool


class ArchiveSessionRequest(BaseModel):
    """归档开关：true 归档，false 恢复。"""

    archived: bool
