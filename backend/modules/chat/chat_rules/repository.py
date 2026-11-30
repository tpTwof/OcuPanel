"""累计输入、事实、分级决策及版本化行动卡的存储。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Iterable

from core import db

from modules.chat.repository import iso


SCHEMA = """
CREATE TABLE IF NOT EXISTS care_facts (
    id             TEXT PRIMARY KEY,
    session_id     TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    fact_key       TEXT NOT NULL,
    value          TEXT NOT NULL,
    source_type    TEXT NOT NULL,
    source_ref     TEXT NOT NULL DEFAULT '',
    laterality     TEXT NOT NULL DEFAULT 'unknown',
    event_time     TEXT NOT NULL DEFAULT 'unknown',
    confirm_status TEXT NOT NULL DEFAULT 'clear',
    subject        TEXT NOT NULL DEFAULT 'self',
    recorded_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_care_fact_session ON care_facts(session_id, recorded_at);
-- 同一句读出来的同一项事实只存一次：复评时重算是常态，重复入库会让审计变糊。
CREATE UNIQUE INDEX IF NOT EXISTS idx_care_fact_unique
    ON care_facts(session_id, fact_key, source_ref);

CREATE TABLE IF NOT EXISTS care_decisions (
    id            TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    level         TEXT NOT NULL,
    payload       TEXT NOT NULL,
    input_version INTEGER NOT NULL DEFAULT 0,
    created_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_care_decision_session ON care_decisions(session_id, created_at);

CREATE TABLE IF NOT EXISTS care_cards (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    decision_id TEXT NOT NULL,
    version     INTEGER NOT NULL,
    payload     TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_care_card_session ON care_cards(session_id, version DESC);

CREATE TABLE IF NOT EXISTS care_materials (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL DEFAULT 'report_text',
    text       TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS care_events (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(session_id, version)
);
"""


def add_facts(session_id: str, facts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """追加事实。追问中的更正是新增一条，旧记录保留，不做覆盖式改写。

    同一 (项, 原文位置) 只入库一次：复评时会把整段描述重新解析一遍，
    没有这条约束的话每评一次就多一份重复事实。
    """
    ts = db.now()
    stored: list[dict[str, Any]] = []
    with db.connect() as conn:
        for fact in facts:
            fact_id = db.new_id()
            cursor = conn.execute(
                "INSERT OR IGNORE INTO care_facts (id, session_id, fact_key, value, source_type,"
                " source_ref, laterality, event_time, confirm_status, subject, recorded_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    fact_id, session_id, fact.get("key", ""), str(fact.get("value", "")),
                    fact.get("source_type", "patient_report"), fact.get("source_ref", ""),
                    fact.get("laterality", "unknown"), fact.get("event_time", "unknown"),
                    fact.get("confirm_status", "clear"), fact.get("subject", "self"), ts,
                ),
            )
            if cursor.rowcount:
                stored.append({**fact, "fact_id": fact_id, "recorded_at": iso(ts)})
    return stored


def load_input(session_id: str) -> dict[str, Any]:
    """读取累积的原始输入：主诉文字、结构化回答、急症短表单选项。"""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT complaint, answers, flags FROM care_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    if not row:
        return {"complaint": "", "answers": {}, "flags": []}
    try:
        answers = json.loads(row["answers"] or "{}")
    except json.JSONDecodeError:
        answers = {}
    try:
        flags = json.loads(row["flags"] or "[]")
    except json.JSONDecodeError:
        flags = []
    return {"complaint": row["complaint"] or "", "answers": answers, "flags": flags}


def merge_input(
    current: dict[str, Any], *, text: str = "", answers: dict[str, str] | None = None,
    flags: Iterable[str] = (),
) -> dict[str, Any]:
    """保留本次发作的原话、阳性回答和急症选项。"""
    complaint = current["complaint"]
    text = (text or "").strip()
    if text:
        complaint = f"{complaint}\n{text}".strip() if complaint else text
    merged_answers = dict(current["answers"])
    for key, value in (answers or {}).items():
        if value in ("yes", "no", "unknown"):
            # 本次发作的阳性不能被后续单次否认抹去；原回答仍存事件供核对。
            if merged_answers.get(key) != "yes":
                merged_answers[key] = value
    merged_flags = list(current["flags"])
    for flag in flags:
        if flag not in merged_flags:
            merged_flags.append(flag)
    return {"complaint": complaint, "answers": merged_answers, "flags": merged_flags}


def append_input(
    session_id: str, *, text: str = "", answers: dict[str, str] | None = None,
    flags: Iterable[str] | None = None,
) -> dict[str, Any]:
    """记录原始输入事件，并更新该会话的累积输入。"""
    flags = list(flags or [])
    merged = merge_input(load_input(session_id), text=text, answers=answers, flags=flags)
    with db.connect() as conn:
        version = input_version(session_id) + 1
        conn.execute(
            "INSERT INTO care_events (id, session_id, version, payload, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (db.new_id(), session_id, version,
             json.dumps({"text": text.strip(), "answers": answers or {}, "flags": flags},
                        ensure_ascii=False), db.now()),
        )
        conn.execute(
            "UPDATE care_sessions SET complaint = ?, answers = ?, flags = ?, updated_at = ?"
            " WHERE id = ?",
            (
                merged["complaint"],
                json.dumps(merged["answers"], ensure_ascii=False),
                json.dumps(merged["flags"], ensure_ascii=False),
                db.now(), session_id,
            ),
        )
    return merged


def input_version(session_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM care_events WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    return int(row["version"])


def latest_event(session_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, version, payload FROM care_events"
            " WHERE session_id = ? ORDER BY version DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    return {**dict(row), "payload": json.loads(row["payload"])} if row else None


def list_events(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_events WHERE session_id = ? ORDER BY version", (session_id,),
        ).fetchall()
    return [{"id": row["id"], "version": row["version"],
             "payload": json.loads(row["payload"]), "created_at": iso(row["created_at"])}
            for row in rows]


def update_explanation(decision_id: str, decision: dict[str, Any],
                       card: dict[str, Any], reply: dict[str, Any]) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE care_decisions SET payload = ? WHERE id = ?",
                     (json.dumps(decision, ensure_ascii=False), decision_id))
        conn.execute("UPDATE care_cards SET payload = ? WHERE id = ?",
                     (json.dumps(card, ensure_ascii=False), card["card_id"]))
        conn.execute("UPDATE care_messages SET text = ?, meta = ? WHERE id = ?",
                     (reply["text"], json.dumps(reply["meta"], ensure_ascii=False), reply["id"]))


def previous_referral(session_id: str) -> dict[str, Any] | None:
    """保留同次发作已触发的最高就医级别及其规则依据。"""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, payload FROM care_decisions WHERE session_id = ?"
            " AND level IN ('emergency', 'urgent', 'routine')"
            " ORDER BY CASE level WHEN 'emergency' THEN 3 WHEN 'urgent' THEN 2 ELSE 1 END DESC,"
            " input_version DESC, rowid DESC LIMIT 1", (session_id,),
        ).fetchone()
    return {"decision_id": row["id"], **json.loads(row["payload"])} if row else None


def list_facts(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_facts WHERE session_id = ? ORDER BY recorded_at, rowid",
            (session_id,),
        ).fetchall()
    return [
        {
            "fact_id": row["id"],
            "key": row["fact_key"],
            "value": row["value"],
            "source_type": row["source_type"],
            "source_ref": row["source_ref"],
            "laterality": row["laterality"],
            "event_time": row["event_time"],
            "confirm_status": row["confirm_status"],
            "subject": row["subject"],
            "recorded_at": iso(row["recorded_at"]),
        }
        for row in rows
    ]


def add_decision(session_id: str, payload: dict[str, Any], *, level: str,
                 input_version: int) -> str:
    decision_id = db.new_id()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_decisions (id, session_id, level, payload, input_version, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (decision_id, session_id, level, json.dumps(payload, ensure_ascii=False),
             input_version, db.now()),
        )
    return decision_id


def next_card_version(session_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 AS next FROM care_cards WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    return int(row["next"])


def add_card(session_id: str, decision_id: str, card_id: str, version: int,
             payload: dict[str, Any]) -> dict[str, Any]:
    ts = db.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_cards (id, session_id, decision_id, version, payload, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (card_id, session_id, decision_id, version,
             json.dumps(payload, ensure_ascii=False), ts),
        )
        conn.execute(
            "UPDATE care_sessions SET updated_at = ?, last_card_id = ? WHERE id = ?",
            (ts, card_id, session_id),
        )
    return {"card_id": card_id, "version": version, "created_at": iso(ts)}


def latest_card(session_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM care_cards WHERE session_id = ? ORDER BY version DESC LIMIT 1",
            (session_id,),
        ).fetchone()
    return _card_row(row) if row else None


def get_card(card_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM care_cards WHERE id = ?", (card_id,)).fetchone()
    return _card_row(row) if row else None


def _card_row(row: sqlite3.Row) -> dict[str, Any]:
    payload = json.loads(row["payload"])
    payload["card_id"] = row["id"]
    payload["version"] = row["version"]
    payload["session_id"] = row["session_id"]
    payload["decision_id"] = row["decision_id"]
    payload.setdefault("generated_at", iso(row["created_at"]))
    return payload


def list_cards(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM care_cards WHERE session_id = ? ORDER BY version ASC",
            (session_id,),
        ).fetchall()
    return [_card_row(row) for row in rows]


def get_decision(session_id: str, decision_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT payload FROM care_decisions WHERE session_id = ? AND id = ?",
            (session_id, decision_id),
        ).fetchone()
    return {"decision_id": decision_id, **json.loads(row["payload"])} if row else None


def list_decisions(session_id: str) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, payload FROM care_decisions WHERE session_id = ? ORDER BY input_version, rowid",
            (session_id,),
        ).fetchall()
    return [{"decision_id": row["id"], **json.loads(row["payload"])} for row in rows]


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
