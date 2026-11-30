"""会话数据访问：`conversations` 与 `messages` 两张表。

本模块拥有这两张表的建表与读写，不含业务判断。连接与事务来自 `core.db`。
登录态在 `modules/user/sessions.py`，患者侧记录在 `modules/chat/repository.py`。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from core import db
from modules.conversation.models import MessageRecord, SessionRecord

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    meta            TEXT NOT NULL DEFAULT '{}',
    created_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id, created_at);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------
def create_conversation(
    user_id: str,
    title: str,
    conversation_id: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """新建会话。允许传入连接，以便与患者记录的写入共用一个事务。"""
    cid = conversation_id or db.new_id()
    ts = db.now()
    sql = (
        "INSERT INTO conversations (id, user_id, title, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)"
    )
    params = (cid, user_id, title[:60], ts, ts)
    if conn is not None:
        conn.execute(sql, params)
    else:
        with db.connect() as own:
            own.execute(sql, params)
    return {"id": cid, "title": title[:60], "created_at": ts, "updated_at": ts}


def list_conversations(user_id: str, limit: int = 50) -> list[SessionRecord]:
    """只返回该用户自己的会话——user_id 是函数必填参数，避免漏加过滤条件。"""
    sql = (
        "SELECT id, title, created_at, updated_at FROM conversations"
        " WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?"
    )
    with db.connect() as conn:
        rows = conn.execute(sql, (user_id, limit)).fetchall()
    return [dict(r) for r in rows]


def get_conversation(user_id: str, conversation_id: str) -> SessionRecord | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, title, created_at, updated_at FROM conversations"
            " WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def rename_conversation(user_id: str, conversation_id: str, title: str) -> bool:
    with db.connect() as conn:
        cursor = conn.execute(
            "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            (title[:60], db.now(), conversation_id, user_id),
        )
        return cursor.rowcount > 0


def delete_conversation(user_id: str, conversation_id: str) -> int:
    """删除会话，返回实际删除的行数。

    调用方靠这个返回值区分"真删了"和"这条根本不属于你/不存在"——
    SQL 里的 user_id 保证了越权删不掉，但不看 rowcount 的接口会对越权请求回 200。
    """
    with db.connect() as conn:
        cur = conn.execute(
            "DELETE FROM conversations WHERE id = ? AND user_id = ?", (conversation_id, user_id)
        )
        return cur.rowcount or 0


# ---------------------------------------------------------------------------
# 消息
# ---------------------------------------------------------------------------
def list_messages(user_id: str, conversation_id: str) -> list[MessageRecord]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content, meta, created_at FROM messages"
            " WHERE conversation_id = ? AND user_id = ? ORDER BY created_at ASC, rowid ASC",
            (conversation_id, user_id),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        try:
            item["meta"] = json.loads(item["meta"] or "{}")
        except json.JSONDecodeError:
            item["meta"] = {}
        out.append(item)
    return out


def add_message(
    user_id: str,
    conversation_id: str,
    role: str,
    content: str,
    meta: dict | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    mid = db.new_id()
    ts = db.now()

    def _write(target: sqlite3.Connection) -> None:
        target.execute(
            "INSERT INTO messages (id, conversation_id, user_id, role, content, meta, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (mid, conversation_id, user_id, role, content,
             json.dumps(meta or {}, ensure_ascii=False), ts),
        )
        target.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ? AND user_id = ?",
            (ts, conversation_id, user_id),
        )

    if conn is not None:
        _write(conn)
    else:
        with db.connect() as own:
            _write(own)
    return {"id": mid, "role": role, "content": content, "meta": meta or {}, "created_at": ts}


def conversation_stats(user_id: str) -> dict[str, Any]:
    """账号概览用：会话数与最近一条时间。"""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total, MAX(updated_at) AS last FROM conversations"
            " WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return {"total": row["total"] or 0, "last_at": row["last"]}


def stats(user_id: str) -> dict[str, Any]:
    """模块内沿用 `stats` 这个名字（service 层调用）。"""
    return conversation_stats(user_id)
