"""SQLite storage for conversations, messages, and turn lifecycle."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from typing import Any

from core import config, db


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


MESSAGE_COLUMNS = (
    "id, session_id, sequence, role, kind, text, status, reply_to, card_id, "
    "client_message_id, quote_message_id, corrects_message_id, meta, created_at"
)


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
            f"SELECT {MESSAGE_COLUMNS} FROM care_messages WHERE session_id = ? AND id = ?",
            (session_id, message_id),
        ).fetchone()
    return _message_row(row) if row else None


def list_messages(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT {MESSAGE_COLUMNS} FROM care_messages WHERE session_id = ? ORDER BY sequence",
            (session_id,),
        ).fetchall()
    return [_message_row(row) for row in rows]


def list_messages_page(session_id: str, limit: int,
                       anchor: int | None) -> list[dict[str, Any]]:
    """分页取较早的一段：第一页是最新一段，页内仍按 sequence 升序。"""
    sql = f"SELECT {MESSAGE_COLUMNS} FROM care_messages WHERE session_id = ?"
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
    sql = (f"SELECT {MESSAGE_COLUMNS} FROM care_messages WHERE session_id = ?"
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


def renew_turn(session_id: str, client_message_id: str) -> bool:
    with db.connect() as conn:
        result = conn.execute(
            "UPDATE care_turns SET updated_at = ? WHERE session_id = ? AND client_message_id = ?"
            " AND status = 'generating'",
            (db.now(), session_id, client_message_id),
        )
        return result.rowcount == 1


def claim_stale_turn(session_id: str, client_message_id: str, stale_before: float) -> bool:
    """接管一个过期未推进的轮（进程崩溃遗留），成功返回 True。

    只有状态为 generating/cancelling 且最后心跳早于 `stale_before` 时才更新，
    并发重发时只有一个请求能接管，其余仍走 409。
    """
    with db.connect() as conn:
        cursor = conn.execute(
            "UPDATE care_turns SET status = 'generating', cancel_requested = 0, updated_at = ?"
            " WHERE session_id = ? AND client_message_id = ?"
            " AND status IN ('generating', 'cancelling') AND updated_at < ?",
            (db.now(), session_id, client_message_id, stale_before),
        )
        return (cursor.rowcount or 0) == 1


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


def _state_json(state: dict[str, Any] | None) -> str:
    """限制结构化状态大小；请求快照与停止时的半截正文由各自上限约束，必须完整保留。"""
    context = dict(state or {})
    request = context.pop("request", None)
    partial = context.pop("partial_text", None)
    if len(json.dumps(context, ensure_ascii=False).encode("utf-8")) > 8192:
        context = {}
    if request is not None:
        context["request"] = request
    if partial:
        context["partial_text"] = partial
    return json.dumps(context, ensure_ascii=False)


def _run_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "run_id": row["id"],
        "session_id": row["session_id"],
        "client_message_id": row["client_message_id"],
        "flow": row["flow"],
        "status": row["status"],
        "cursor": row["cursor"],
        "state": json.loads(row["state_json"]),
        "version": row["version"],
        "created_at": iso(row["created_at"]),
        "updated_at": iso(row["updated_at"]),
        "_updated_at": row["updated_at"],
    }


def create_run(session_id: str, client_message_id: str, flow: str,
               state: dict[str, Any] | None = None) -> dict[str, Any]:
    """建（或复用）一次多步任务；同一消息 ID 重试时复位为 running。

    首次创建时写入 `state`（含恢复所需的请求快照）；重试不覆盖已有状态。
    """
    ts = db.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_runs (id, session_id, client_message_id, flow, status, state_json, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'running', ?, ?, ?)"
            " ON CONFLICT(session_id, client_message_id) DO UPDATE SET"
            " status = 'running', updated_at = excluded.updated_at",
            (db.new_id(), session_id, client_message_id, flow, _state_json(state), ts, ts),
        )
        row = conn.execute(
            "SELECT * FROM care_runs WHERE session_id = ? AND client_message_id = ?",
            (session_id, client_message_id),
        ).fetchone()
    return _run_row(row)


def get_run(session_id: str, client_message_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM care_runs WHERE session_id = ? AND client_message_id = ?",
            (session_id, client_message_id),
        ).fetchone()
    return _run_row(row) if row else None


def finish_run(session_id: str, client_message_id: str, status: str,
               state: dict[str, Any] | None = None) -> bool:
    """替换阶段状态；请求快照始终保留，同 ID 续跑与幂等回放都靠它。"""
    next_state = _state_json(state)
    with db.connect() as conn:
        cursor = conn.execute(
            "UPDATE care_runs SET status = ?, state_json = CASE"
            " WHEN json_type(state_json, '$.request') = 'object'"
            " THEN json_set(?, '$.request', json_extract(state_json, '$.request')) ELSE ? END, updated_at = ?"
            " WHERE session_id = ? AND client_message_id = ?",
            (status, next_state, next_state, db.now(), session_id, client_message_id),
        )
        return (cursor.rowcount or 0) == 1


def record_step(run_id: str, step_key: str, kind: str, input_digest: str,
                output: dict[str, Any] | None = None) -> None:
    """记录一步完成；同一 step_key 只覆盖摘要，不重复执行。"""
    ts = db.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_run_steps (run_id, step_key, kind, status, input_digest, output_json, updated_at)"
            " VALUES (?, ?, ?, 'done', ?, ?, ?)"
            " ON CONFLICT(run_id, step_key) DO UPDATE SET"
            " status = 'done', output_json = excluded.output_json, updated_at = excluded.updated_at",
            (run_id, step_key, kind, input_digest,
             json.dumps(output or {}, ensure_ascii=False), ts),
        )
        # 步骤推进也算心跳：生成中不会被误判为中断。
        conn.execute("UPDATE care_runs SET updated_at = ?, version = version + 1 WHERE id = ?", (ts, run_id))


def force_cancel_turn(session_id: str, client_message_id: str) -> str:
    """本进程已没有运行线程（崩溃/重启遗留）时，直接把 cancelling 落为 cancelled。"""
    with db.connect() as conn:
        conn.execute(
            "UPDATE care_turns SET status = 'cancelled', updated_at = ?"
            " WHERE session_id = ? AND client_message_id = ? AND status IN ('generating', 'cancelling')",
            (db.now(), session_id, client_message_id),
        )
        row = conn.execute(
            "SELECT status FROM care_turns WHERE session_id = ? AND client_message_id = ?",
            (session_id, client_message_id),
        ).fetchone()
    return row["status"]


def list_steps(run_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT step_key, kind, status, input_digest, output_json, updated_at"
            " FROM care_run_steps WHERE run_id = ? ORDER BY updated_at, rowid", (run_id,),
        ).fetchall()
    return [
        {
            "step_key": row["step_key"], "kind": row["kind"], "status": row["status"],
            "input_digest": row["input_digest"], "output": json.loads(row["output_json"]),
            "updated_at": iso(row["updated_at"]),
        }
        for row in rows
    ]


def pending_runs(session_id: str) -> list[dict[str, Any]]:
    """该会话里可续跑的 run：仍在生成、已停止，或续跑失败后保留了断点。

    `stale` 表示已超过心跳阈值（可被接管）或已被停止，前端据此显示“继续”。
    """
    cutoff = db.now() - config.CHAT_TURN_STALE_SECONDS
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_runs WHERE session_id = ? AND"
            " (status IN ('running', 'cancelled') OR"
            " (status = 'failed' AND json_type(state_json, '$.partial_text') = 'text'))"
            " ORDER BY updated_at DESC", (session_id,),
        ).fetchall()
    items = []
    for row in rows:
        steps = list_steps(row["id"])
        items.append({
            "client_message_id": row["client_message_id"],
            "flow": row["flow"],
            "status": row["status"],
            "updated_at": iso(row["updated_at"]),
            "stale": row["status"] != "running" or row["updated_at"] < cutoff,
            "steps_done": [step["step_key"] for step in steps],
        })
    return items


SCHEMA = """
CREATE TABLE IF NOT EXISTS care_sessions (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT REFERENCES users(id) ON DELETE CASCADE,
    guest_key_hash  TEXT,
    title           TEXT NOT NULL DEFAULT '',
    complaint       TEXT NOT NULL DEFAULT '',
    answers         TEXT NOT NULL DEFAULT '{}',
    flags           TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'open',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    last_card_id    TEXT,
    pinned_at       REAL DEFAULT NULL,
    archived_at     REAL DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_care_session_user ON care_sessions(user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_care_session_guest ON care_sessions(guest_key_hash, updated_at DESC);

CREATE TABLE IF NOT EXISTS care_session_tags (
    session_id TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    tag        TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (session_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_care_session_tag_tag ON care_session_tags(tag, session_id);

-- 规则表下线后这张表只保留定义：care_messages.card_id 的外键仍然指向它，
-- 重建 care_messages 会改写外键，所以不删表、也不再写入。
CREATE TABLE IF NOT EXISTS care_cards (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    decision_id TEXT NOT NULL,
    version     INTEGER NOT NULL,
    payload     TEXT NOT NULL,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS care_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'completed',
    client_message_id TEXT,
    request_hash TEXT,
    reply_to TEXT REFERENCES care_messages(id),
    card_id TEXT REFERENCES care_cards(id) ON DELETE SET NULL,
    quote_message_id TEXT,
    corrects_message_id TEXT,
    meta TEXT NOT NULL DEFAULT '{}',
    response TEXT,
    created_at REAL NOT NULL,
    UNIQUE(session_id, sequence),
    UNIQUE(session_id, client_message_id)
);

-- 停止回复：generating -> cancelling -> cancelled/completed/failed。
-- 运行线程在检查点收到停止信号后退出；cancelled 的轮可用同一消息 ID 续跑。
CREATE TABLE IF NOT EXISTS care_turns (
    session_id       TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    client_message_id TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'generating',
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    updated_at       REAL NOT NULL,
    PRIMARY KEY (session_id, client_message_id)
);
CREATE INDEX IF NOT EXISTS idx_care_turn_session ON care_turns(session_id, updated_at);

-- 多步任务：一次建议流程 / 技能处理一条 run。
-- state_json 保存结构化任务状态与恢复请求快照。附件正文由各自的存储路径管理。
CREATE TABLE IF NOT EXISTS care_runs (
    id                TEXT PRIMARY KEY,
    session_id        TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    client_message_id TEXT NOT NULL,
    flow              TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'running',
    cursor            TEXT NOT NULL DEFAULT '',
    state_json        TEXT NOT NULL DEFAULT '{}',
    version           INTEGER NOT NULL DEFAULT 1,
    created_at        REAL NOT NULL,
    updated_at        REAL NOT NULL,
    UNIQUE(session_id, client_message_id)
);
CREATE INDEX IF NOT EXISTS idx_care_run_pending ON care_runs(session_id, status, updated_at);

-- 步骤存档：step_key 由工具名 + 参数摘要组成，重跑时同一 key 只覆盖、不重复执行副作用。
CREATE TABLE IF NOT EXISTS care_run_steps (
    run_id       TEXT NOT NULL REFERENCES care_runs(id) ON DELETE CASCADE,
    step_key     TEXT NOT NULL,
    kind         TEXT NOT NULL DEFAULT 'tool',
    status       TEXT NOT NULL DEFAULT 'done',
    input_digest TEXT NOT NULL DEFAULT '',
    output_json  TEXT NOT NULL DEFAULT '{}',
    updated_at   REAL NOT NULL,
    PRIMARY KEY (run_id, step_key)
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    from modules.chat.utils import repository as records

    for statement in "\n".join((SCHEMA, records.SCHEMA)).split(";"):
        if statement.strip():
            conn.execute(statement)
    records.migrate_schema(conn)
    # 旧库只加列、不重建表：重建会改写外键指向，留下指向已消失表的外键。
    session_columns = {row["name"] for row in conn.execute("PRAGMA table_info(care_sessions)")}
    for name in ("pinned_at", "archived_at"):
        if name not in session_columns:
            conn.execute(f"ALTER TABLE care_sessions ADD COLUMN {name} REAL DEFAULT NULL")
    message_columns = {row["name"] for row in conn.execute("PRAGMA table_info(care_messages)")}
    for name in ("quote_message_id", "corrects_message_id"):
        if name not in message_columns:
            conn.execute(f"ALTER TABLE care_messages ADD COLUMN {name} TEXT")
    # 索引必须等列补齐之后再建：旧库在 SCHEMA 阶段还没有这两列。
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_care_session_user_state"
        " ON care_sessions(user_id, archived_at DESC, pinned_at DESC, updated_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_care_session_guest_state"
        " ON care_sessions(guest_key_hash, archived_at DESC, pinned_at DESC, updated_at DESC)"
    )


def export_session(session_id: str) -> dict[str, Any] | None:
    """导出单个会话的全部记录（隐私条款里的"导出"入口）。

    规则表下线后不再导出事实、评估与卡片：那些数据留在库里，但不再是本产品的产出。
    """
    from modules.chat.utils import repository as records

    session = get_session(session_id)
    if not session:
        return None
    return {
        "session": session,
        "messages": list_messages(session_id),
        "reminders": records.list_reminders(session_id),
        "summary": records.latest_summary(session_id),
        "summaries": records.list_summaries(session_id),
    }
