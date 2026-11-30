"""消息、已保存响应及生成中的回合状态。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from core import db

from modules.chat.repositories.sessions import iso


def add_message(session_id: str, *, role: str, text: str, kind: str,
                meta: dict[str, Any] | None = None, card_id: str | None = None,
                reply_to: str | None = None, client_message_id: str | None = None,
                request_hash: str | None = None, status: str = "completed",
                quote_message_id: str | None = None,
                corrects_message_id: str | None = None) -> dict[str, Any]:
    message_id = db.new_id()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_messages (id, session_id, sequence, role, kind, text, status,"
            " client_message_id, request_hash, reply_to, card_id, meta, created_at,"
            " quote_message_id, corrects_message_id)"
            " VALUES (?, ?, (SELECT COALESCE(MAX(sequence), 0) + 1 FROM care_messages"
            " WHERE session_id = ?), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (message_id, session_id, session_id, role, kind, text, status,
             client_message_id, request_hash, reply_to, card_id,
             json.dumps(meta or {}, ensure_ascii=False), db.now(),
             quote_message_id, corrects_message_id),
        )
    return get_message(session_id, message_id)


def _message_row(row: sqlite3.Row) -> dict[str, Any]:
    meta = json.loads(row["meta"])
    return {"id": row["id"], "session_id": row["session_id"],
            "sequence": row["sequence"], "role": row["role"], "kind": row["kind"],
            "text": row["text"], "status": row["status"], "reply_to": row["reply_to"],
            "card_id": row["card_id"], "client_message_id": row["client_message_id"],
            "quote_message_id": row["quote_message_id"],
            "corrects_message_id": row["corrects_message_id"],
            "ai_generated": row["role"] == "assistant", "bookmarked": bool(meta.get("bookmarked")),
            "feedback_category": meta.get("feedback_category"),
            "meta": meta, "created_at": iso(row["created_at"])}


def get_message(session_id: str, message_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM care_messages WHERE session_id = ? AND id = ?",
            (session_id, message_id),
        ).fetchone()
    return _message_row(row) if row else None


def list_messages(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_messages WHERE session_id = ? ORDER BY sequence", (session_id,),
        ).fetchall()
    return [_message_row(row) for row in rows]


def list_messages_page(session_id: str, limit: int,
                       anchor: int | None) -> list[dict[str, Any]]:
    """分页取较早的一段：第一页是最新一段，页内仍按 sequence 升序。"""
    sql = "SELECT * FROM care_messages WHERE session_id = ?"
    values: list[Any] = [session_id]
    if anchor is not None:
        sql += " AND sequence < ?"
        values.append(anchor)
    values.append(limit)
    with db.connect() as conn:
        rows = conn.execute(sql + " ORDER BY sequence DESC LIMIT ?", values).fetchall()
    # 保持 DESC：调用方多取一条判"是否还有更早的消息"，截取后再反转成页内升序。
    return [_message_row(row) for row in rows]


def list_bookmarks_page(session_id: str, limit: int,
                        anchor: int | None) -> list[dict[str, Any]]:
    """收藏按原会话 sequence 升序，向后翻页。"""
    sql = ("SELECT * FROM care_messages WHERE session_id = ?"
           " AND json_extract(meta, '$.bookmarked') = 1")
    values: list[Any] = [session_id]
    if anchor is not None:
        sql += " AND sequence > ?"
        values.append(anchor)
    values.append(limit)
    with db.connect() as conn:
        rows = conn.execute(sql + " ORDER BY sequence ASC LIMIT ?", values).fetchall()
    return [_message_row(row) for row in rows]


def set_message_flag(session_id: str, message_id: str, key: str, value: Any,
                     conn: sqlite3.Connection | None = None) -> bool:
    """在 care_messages.meta 上幂等写入收藏或反馈，不改写消息或会话时间。"""
    if conn is None:
        with db.transaction() as own:
            return set_message_flag(session_id, message_id, key, value, own)
    row = conn.execute(
        "SELECT meta FROM care_messages WHERE session_id = ? AND id = ?",
        (session_id, message_id),
    ).fetchone()
    if not row:
        return False
    meta = json.loads(row["meta"])
    meta[key] = value
    conn.execute("UPDATE care_messages SET meta = ? WHERE id = ?",
                 (json.dumps(meta, ensure_ascii=False), message_id))
    return True


def message_attempt(session_id: str, client_message_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT request_hash, status, response FROM care_messages"
            " WHERE session_id = ? AND client_message_id = ?", (session_id, client_message_id),
        ).fetchone()
    return dict(row) if row else None


def save_message_response(message_id: str, response: dict[str, Any]) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE care_messages SET response = ? WHERE id = ?",
                     (json.dumps(response, ensure_ascii=False), message_id))


def remove_failed_attempt(session_id: str, client_message_id: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM care_messages WHERE session_id = ? AND client_message_id = ?"
            " AND status = 'failed'", (session_id, client_message_id),
        )


def start_turn(session_id: str, client_message_id: str) -> None:
    """标记本轮模型调用开始；同一消息 ID 重试时重置为 generating。"""
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_turns (session_id, client_message_id, status, cancel_requested, updated_at)"
            " VALUES (?, ?, 'generating', 0, ?)"
            " ON CONFLICT(session_id, client_message_id) DO UPDATE SET"
            " status = 'generating', cancel_requested = 0, updated_at = excluded.updated_at",
            (session_id, client_message_id, db.now()),
        )


def request_cancel(session_id: str, client_message_id: str) -> str | None:
    """请求停止。仅 generating 切到 cancelling，其它状态幂等返回现状；无记录返回 None。"""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT status FROM care_turns WHERE session_id = ? AND client_message_id = ?",
            (session_id, client_message_id),
        ).fetchone()
        if not row:
            return None
        if row["status"] == "generating":
            conn.execute(
                "UPDATE care_turns SET status = 'cancelling', cancel_requested = 1, updated_at = ?"
                " WHERE session_id = ? AND client_message_id = ?",
                (db.now(), session_id, client_message_id),
            )
            return "cancelling"
        return row["status"]


def complete_turn(session_id: str, client_message_id: str) -> bool:
    """模型返回后落地终态：已请求停止则 cancelled，否则 completed。返回是否最终取消。"""
    with db.connect() as conn:
        conn.execute(
            "UPDATE care_turns SET"
            " status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'completed' END,"
            " updated_at = ?"
            " WHERE session_id = ? AND client_message_id = ?"
            " AND status IN ('generating', 'cancelling')",
            (db.now(), session_id, client_message_id),
        )
        row = conn.execute(
            "SELECT status FROM care_turns WHERE session_id = ? AND client_message_id = ?",
            (session_id, client_message_id),
        ).fetchone()
    return row["status"] == "cancelled" if row else False


def fail_turn(session_id: str, client_message_id: str) -> None:
    """模型调用失败：在非终态时落为 failed。"""
    with db.connect() as conn:
        conn.execute(
            "UPDATE care_turns SET status = 'failed', updated_at = ?"
            " WHERE session_id = ? AND client_message_id = ?"
            " AND status IN ('generating', 'cancelling')",
            (db.now(), session_id, client_message_id),
        )


def get_turn(session_id: str, client_message_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT session_id, client_message_id, status, cancel_requested, updated_at"
            " FROM care_turns WHERE session_id = ? AND client_message_id = ?",
            (session_id, client_message_id),
        ).fetchone()
    if not row:
        return None
    return {
        "session_id": row["session_id"],
        "client_message_id": row["client_message_id"],
        "status": row["status"],
        "cancel_requested": bool(row["cancel_requested"]),
        "updated_at": iso(row["updated_at"]),
    }
