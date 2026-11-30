"""问询会话的归属、历史列表与管理。"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime
from typing import Any

from core import db


def iso(timestamp: float | None) -> str:
    if not timestamp:
        return ""
    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")


def guest_key_hash(guest_key: str) -> str:
    return hashlib.sha256((guest_key or "").encode("utf-8")).hexdigest()


def create_session(
    *,
    conn: sqlite3.Connection | None = None,
    user_id: str | None,
    guest_key: str | None,
    conversation_id: str | None,
    title: str,
    session_id: str | None = None,
) -> dict[str, Any]:
    sid = session_id or db.new_id()
    ts = db.now()
    params = (
        sid, conversation_id, user_id,
        guest_key_hash(guest_key) if guest_key else None,
        title[:60], ts, ts,
    )
    sql = (
        "INSERT INTO care_sessions"
        " (id, conversation_id, user_id, guest_key_hash, title, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)"
    )
    if conn is not None:
        conn.execute(sql, params)
    else:
        with db.connect() as own:
            own.execute(sql, params)
    return {
        "session_id": sid,
        "conversation_id": conversation_id,
        "user_id": user_id,
        "title": title[:60],
        "status": "open",
        "created_at": iso(ts),
        "updated_at": iso(ts),
        "last_card_id": None,
        "pinned_at": None,
        "archived_at": None,
        "tags": [],
        "_created_at": ts,
    }


def _tags(conn: sqlite3.Connection, session_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT tag FROM care_session_tags WHERE session_id = ? ORDER BY rowid", (session_id,)
    ).fetchall()
    return [row["tag"] for row in rows]


def _row_to_session(row: sqlite3.Row, conn: sqlite3.Connection) -> dict[str, Any]:
    return {
        "session_id": row["id"],
        "conversation_id": row["conversation_id"],
        "user_id": row["user_id"],
        "title": row["title"],
        "status": row["status"],
        "created_at": iso(row["created_at"]),
        "updated_at": iso(row["updated_at"]),
        "last_card_id": row["last_card_id"],
        "pinned_at": iso(row["pinned_at"]) if row["pinned_at"] else None,
        "archived_at": iso(row["archived_at"]) if row["archived_at"] else None,
        "tags": _tags(conn, row["id"]),
    }


def get_session(session_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM care_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        return _row_to_session(row, conn) if row else None


def guest_key_hash_for_session(session_id: str) -> str | None:
    """匿名会话的认领哈希。

    独立函数而不是塞进 `get_session` 的返回：会话结构会原样回给客户端，
    认证用的哈希不该出现在响应里。
    """
    with db.connect() as conn:
        row = conn.execute(
            "SELECT guest_key_hash FROM care_sessions WHERE id = ?", (session_id,)
        ).fetchone()
    return row["guest_key_hash"] if row else None


def list_sessions(user_id: str, limit: int = -1, archived: bool = False) -> list[dict[str, Any]]:
    """账号会话列表。身份谓词必须在 WHERE 第一条件，归档列表不带旧对话。"""
    state = "archived_at IS NOT NULL" if archived else "archived_at IS NULL"
    order = ("archived_at DESC, id DESC" if archived else
             "(pinned_at IS NOT NULL) DESC, pinned_at DESC, updated_at DESC, id DESC")
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM care_sessions WHERE user_id = ? AND {state} ORDER BY {order} LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [_row_to_session(row, conn) for row in rows]


def list_guest_sessions(guest_key: str, limit: int = 50,
                        archived: bool = False) -> list[dict[str, Any]]:
    """匿名会话列表：只用 `user_id IS NULL AND guest_key_hash` 认领。"""
    state = "archived_at IS NOT NULL" if archived else "archived_at IS NULL"
    order = ("archived_at DESC, id DESC" if archived else
             "(pinned_at IS NOT NULL) DESC, pinned_at DESC, updated_at DESC, id DESC")
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_sessions WHERE user_id IS NULL AND guest_key_hash = ?"
            f" AND {state} ORDER BY {order} LIMIT ?", (guest_key_hash(guest_key), limit),
        ).fetchall()
        return [_row_to_session(row, conn) for row in rows]


def set_pin(session_id: str, pinned: bool) -> float | None:
    """置顶或取消置顶，返回更新后的 epoch 秒；重复提交同一目标值不刷新时间戳。"""
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT pinned_at FROM care_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if not row:
            return None
        current = row["pinned_at"]
        if pinned and current is None:
            current = db.now()
            conn.execute(
                "UPDATE care_sessions SET pinned_at = ? WHERE id = ?", (current, session_id)
            )
        elif not pinned and current is not None:
            current = None
            conn.execute("UPDATE care_sessions SET pinned_at = NULL WHERE id = ?", (session_id,))
        return current


def set_archive(session_id: str, archived: bool) -> dict[str, float | None]:
    """归档或恢复。归档清掉置顶且不写 updated_at；恢复保留原 updated_at。"""
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT archived_at, pinned_at FROM care_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if not row:
            return {"archived_at": None, "pinned_at": None}
        archived_at = row["archived_at"]
        pinned_at = row["pinned_at"]
        if archived and archived_at is None:
            archived_at = db.now()
            pinned_at = None
            conn.execute(
                "UPDATE care_sessions SET archived_at = ?, pinned_at = NULL WHERE id = ?",
                (archived_at, session_id),
            )
        elif not archived and archived_at is not None:
            archived_at = None
            conn.execute(
                "UPDATE care_sessions SET archived_at = NULL WHERE id = ?", (session_id,)
            )
        return {"archived_at": archived_at, "pinned_at": pinned_at}


def replace_tags(session_id: str, tags: list[str],
                 conn: sqlite3.Connection | None = None) -> list[str]:
    """整组替换标签：重复提交结果相同，且不改写会话的 updated_at。"""
    if conn is None:
        with db.transaction() as own:
            return replace_tags(session_id, tags, own)
    conn.execute("DELETE FROM care_session_tags WHERE session_id = ?", (session_id,))
    ts = db.now()
    for tag in tags:
        conn.execute(
            "INSERT OR IGNORE INTO care_session_tags (session_id, tag, created_at)"
            " VALUES (?, ?, ?)", (session_id, tag, ts),
        )
    return _tags(conn, session_id)


def _snippet(conn: sqlite3.Connection, session_id: str, query: str) -> str | None:
    """最近一条命中消息中含命中词的纯文本片段，最多 120 字符。"""
    needle = query.lower()
    rows = conn.execute(
        "SELECT text FROM care_messages WHERE session_id = ?"
        " AND role IN ('user', 'assistant') ORDER BY sequence DESC", (session_id,),
    ).fetchall()
    for row in rows:
        text = row["text"] or ""
        index = text.lower().find(needle)
        if index >= 0:
            end = min(len(text), index + 120)
            return text[max(0, end - 120):end]
    return None


def search_sessions(*, user_id: str | None, guest_hash: str | None, scope: str,
                    query: str, field: str, date_from: float | None, date_until: float | None,
                    pinned: bool | None, tag: str | None, limit: int,
                    anchor: tuple[float, str] | None) -> tuple[list[dict[str, Any]], bool]:
    """按身份范围检索；游标锚点是 (updated_at, session_id)，只取更早的页。"""
    # 身份谓词必须是 WHERE 第一条件，避免任何形状的请求越过归属过滤。
    if user_id:
        conditions = ["user_id = ?"]
        values: list[Any] = [user_id]
    else:
        conditions = ["user_id IS NULL AND guest_key_hash = ?"]
        values = [guest_hash]
    if scope == "active":
        conditions.append("archived_at IS NULL")
    elif scope == "archived":
        conditions.append("archived_at IS NOT NULL")
    if pinned is True:
        conditions.append("pinned_at IS NOT NULL")
    elif pinned is False:
        conditions.append("pinned_at IS NULL")
    if tag:
        conditions.append(
            "EXISTS (SELECT 1 FROM care_session_tags st WHERE st.session_id = care_sessions.id"
            " AND st.tag = ?)"
        )
        values.append(tag)
    if query:
        if field == "title":
            conditions.append("instr(lower(title), lower(?)) > 0")
        else:
            conditions.append(
                "EXISTS (SELECT 1 FROM care_messages sm WHERE sm.session_id = care_sessions.id"
                " AND sm.role IN ('user', 'assistant') AND instr(lower(sm.text), lower(?)) > 0)"
            )
        values.append(query)
    if date_from is not None:
        conditions.append("updated_at >= ?")
        values.append(date_from)
    if date_until is not None:
        conditions.append("updated_at < ?")
        values.append(date_until)
    if anchor is not None:
        conditions.append("(updated_at < ? OR (updated_at = ? AND id < ?))")
        values.extend((anchor[0], anchor[0], anchor[1]))
    values.append(limit + 1)
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_sessions WHERE " + " AND ".join(conditions)
            + " ORDER BY updated_at DESC, id DESC LIMIT ?", values,
        ).fetchall()
        items = []
        for row in rows[:limit]:
            item = _row_to_session(row, conn)
            item["snippet"] = _snippet(conn, row["id"], query) if field == "body" and query else None
            # 游标锚点用 epoch，响应里只给 ISO；service 取出后删掉这个内部字段。
            item["_updated_at"] = row["updated_at"]
            items.append(item)
    return items, len(rows) > limit


def touch_session(session_id: str, *, title: str | None = None,
                  last_card_id: str | None = None) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE care_sessions SET updated_at = ?,"
            " title = COALESCE(?, title), last_card_id = COALESCE(?, last_card_id)"
            " WHERE id = ?",
            (db.now(), title[:60] if title else None, last_card_id, session_id),
        )


def rename_session(session_id: str, title: str) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE care_sessions SET title = ? WHERE id = ?", (title, session_id))


def delete_session(session_id: str) -> int:
    """删除会话及其全部记录。外键级联保证不留孤儿行。"""
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM care_sessions WHERE id = ?", (session_id,))
        return cur.rowcount or 0


def session_count(user_id: str) -> dict[str, Any]:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total, MAX(updated_at) AS last FROM care_sessions WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return {"total": row["total"] or 0, "last_at": row["last"]}


def purge_guest_sessions(days: int) -> int:
    """清理过期的匿名会话。0 或负数表示不清理。"""
    if days <= 0:
        return 0
    cutoff = db.now() - days * 86400
    with db.connect() as conn:
        cur = conn.execute(
            "DELETE FROM care_sessions WHERE user_id IS NULL AND updated_at < ?", (cutoff,)
        )
        return cur.rowcount or 0
