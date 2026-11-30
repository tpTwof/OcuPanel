"""资料、提醒、就医摘要及个人记录的存储。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from core import db

from modules.chat.repositories.sessions import iso, guest_key_hash


def add_material(session_id: str, text: str, kind: str = "report_text") -> dict[str, Any]:
    material_id = db.new_id()
    ts = db.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_materials (id, session_id, kind, text, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (material_id, session_id, kind, text, ts),
        )
        conn.execute(
            "UPDATE care_sessions SET updated_at = ? WHERE id = ?", (ts, session_id)
        )
    return {"material_id": material_id, "kind": kind, "text": text, "created_at": iso(ts)}


def list_materials(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_materials WHERE session_id = ? ORDER BY created_at, rowid",
            (session_id,),
        ).fetchall()
    return [
        {
            "material_id": row["id"],
            "kind": row["kind"],
            "text": row["text"],
            "created_at": iso(row["created_at"]),
        }
        for row in rows
    ]


def add_reminder(session_id: str, *, due_text: str, note: str, source_kind: str,
                 source_text: str, material_id: str | None = None, material_line: int | None = None,
                 card_id: str | None = None) -> dict[str, Any]:
    reminder_id = db.new_id()
    ts = db.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_reminders (id, session_id, due_text, note, source_kind,"
            " source_text, created_at, material_id, material_line, card_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (reminder_id, session_id, due_text, note, source_kind, source_text, ts,
             material_id, material_line, card_id),
        )
    return {
        "reminder_id": reminder_id,
        "due_text": due_text,
        "note": note,
        "source_kind": source_kind,
        "source_text": source_text,
        "material_id": material_id,
        "material_line": material_line,
        "card_id": card_id,
        "created_at": iso(ts),
    }


def list_reminders(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_reminders WHERE session_id = ? ORDER BY created_at, rowid",
            (session_id,),
        ).fetchall()
    return [_reminder_row(row) for row in rows]


def _reminder_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "reminder_id": row["id"],
        "due_text": row["due_text"],
        "note": row["note"],
        "source_kind": row["source_kind"],
        "source_text": row["source_text"],
        "material_id": row["material_id"],
        "material_line": row["material_line"],
        "card_id": row["card_id"],
        "created_at": iso(row["created_at"]),
    }


def add_summary(session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    summary_id = db.new_id()
    ts = db.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_summaries (id, session_id, payload, created_at)"
            " VALUES (?, ?, ?, ?)",
            (summary_id, session_id, json.dumps(payload, ensure_ascii=False), ts),
        )
    return {"summary_id": summary_id, "payload": payload, "created_at": iso(ts)}


def latest_summary(session_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM care_summaries WHERE session_id = ? ORDER BY created_at DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    if not row:
        return None
    return _summary_row(row)


def summary_for_advice(session_id: str, advice_message_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM care_summaries WHERE session_id = ?"
            " AND json_extract(payload, '$.advice_message_id') = ? ORDER BY created_at DESC LIMIT 1",
            (session_id, advice_message_id),
        ).fetchone()
    return _summary_row(row) if row else None


def list_summaries(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_summaries WHERE session_id = ? ORDER BY created_at, rowid", (session_id,),
        ).fetchall()
    return [_summary_row(row) for row in rows]


def _summary_row(row: sqlite3.Row) -> dict[str, Any]:
    return {"summary_id": row["id"], "payload": json.loads(row["payload"]),
            "created_at": iso(row["created_at"])}


def list_personal_records(*, user_id: str | None, guest_key: str | None) -> dict[str, Any]:
    if user_id:
        owner = "session.user_id = ?"
        value = user_id
    elif guest_key:
        owner = "session.user_id IS NULL AND session.guest_key_hash = ?"
        value = guest_key_hash(guest_key)
    else:
        return {"reminders": [], "summaries": []}

    with db.transaction(write=False) as conn:
        reminders = conn.execute(
            "SELECT record.*, session.title AS session_title FROM care_reminders AS record"
            " JOIN care_sessions AS session ON session.id = record.session_id"
            f" WHERE {owner} ORDER BY record.created_at DESC, record.rowid DESC", (value,),
        ).fetchall()
        summaries = conn.execute(
            "SELECT record.* FROM care_summaries AS record"
            " JOIN care_sessions AS session ON session.id = record.session_id"
            f" WHERE {owner} ORDER BY record.created_at DESC, record.rowid DESC", (value,),
        ).fetchall()
    return {
        "reminders": [{**_reminder_row(row), "session_title": row["session_title"]} for row in reminders],
        "summaries": [_summary_row(row) for row in summaries],
    }
