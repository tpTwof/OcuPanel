"""旧会话表的领域类型。

`conversations` / `messages` 两张表存的是"历史回看"用的转录：会话标题、
时间，以及每轮消息的角色与正文。患者问询的结构化记录（事实、决策、卡片、
资料、提醒、摘要）在 `modules.chat.models`。
"""

from __future__ import annotations

from typing import Any, TypedDict


class SessionRecord(TypedDict):
    """一次历史会话的展示信息。"""

    id: str
    title: str
    created_at: float
    updated_at: float


class MessageRecord(TypedDict):
    """一条历史消息。`meta` 是自由结构，由写入方决定。"""

    id: str
    role: str
    content: str
    meta: dict[str, Any]
    created_at: float
