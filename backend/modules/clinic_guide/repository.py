"""门诊宣教数据访问：门店归属、草稿与已发布版本分离、四元组统计。

只建本模块的表；机构账号与门店的绑定在入驻时预置（见 bind_store，仅占位）。
所有关联账号/会话的表均 ON DELETE CASCADE。版本表不含任何患者数据。
"""

from __future__ import annotations

import json
import sqlite3

from core import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS clinic_guide_stores (
    store_id      TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status        TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS clinic_guide_store_owner ON clinic_guide_stores(owner_user_id);

CREATE TABLE IF NOT EXISTS clinic_guide_guides (
    guide_id      TEXT PRIMARY KEY,
    store_id      TEXT NOT NULL REFERENCES clinic_guide_stores(store_id) ON DELETE CASCADE,
    guide_code    TEXT NOT NULL UNIQUE,
    revision      INTEGER NOT NULL DEFAULT 1,
    active_version INTEGER,
    store_name    TEXT NOT NULL,
    campus_scope  TEXT NOT NULL,
    contact_label TEXT NOT NULL,
    contact_phone TEXT NOT NULL,
    draft_items   TEXT NOT NULL DEFAULT '[]',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS clinic_guide_guide_store ON clinic_guide_guides(store_id);

CREATE TABLE IF NOT EXISTS clinic_guide_versions (
    guide_id      TEXT NOT NULL REFERENCES clinic_guide_guides(guide_id) ON DELETE CASCADE,
    version       INTEGER NOT NULL,
    state         TEXT NOT NULL DEFAULT 'active',
    campus_scope  TEXT NOT NULL,
    items         TEXT NOT NULL,
    confirmed_date TEXT,
    valid_until   TEXT,
    contact_label TEXT NOT NULL,
    contact_phone TEXT NOT NULL,
    published_at  REAL NOT NULL,
    withdrawn_at  REAL,
    PRIMARY KEY (guide_id, version)
);

CREATE TABLE IF NOT EXISTS clinic_guide_events (
    id         TEXT PRIMARY KEY,
    store_id   TEXT NOT NULL REFERENCES clinic_guide_stores(store_id) ON DELETE CASCADE,
    version    INTEGER NOT NULL,
    result     TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS clinic_guide_event_store ON clinic_guide_events(store_id, version, result);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def bind_store(store_id: str, owner_user_id: str, status: str = "active") -> None:
    """机构入驻预置门店归属（占位；契约不含开通端点）。"""
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO clinic_guide_stores (store_id, owner_user_id, status) VALUES (?, ?, ?)"
            " ON CONFLICT(store_id) DO UPDATE SET owner_user_id = excluded.owner_user_id, status = excluded.status",
            (store_id, owner_user_id, status),
        )


def get_store(user_id: str, store_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM clinic_guide_stores WHERE store_id = ? AND owner_user_id = ?",
            (store_id, user_id),
        ).fetchone()


def get_guide(user_id: str, guide_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT g.*, s.status AS store_status FROM clinic_guide_guides g"
            " JOIN clinic_guide_stores s ON s.store_id = g.store_id"
            " WHERE g.guide_id = ? AND s.owner_user_id = ?", (guide_id, user_id),
        ).fetchone()


def get_guide_by_code(guide_code: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT g.*, s.status AS store_status FROM clinic_guide_guides g"
            " JOIN clinic_guide_stores s ON s.store_id = g.store_id"
            " WHERE g.guide_code = ?", (guide_code,),
        ).fetchone()


def insert_guide(
    guide_id: str, store_id: str, guide_code: str, store_name: str,
    campus_scope: list[str], contact_label: str, contact_phone: str, now: float,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO clinic_guide_guides"
            " (guide_id, store_id, guide_code, revision, active_version, store_name,"
            "  campus_scope, contact_label, contact_phone, draft_items, created_at, updated_at)"
            " VALUES (?, ?, ?, 1, NULL, ?, ?, ?, ?, '[]', ?, ?)",
            (guide_id, store_id, guide_code, store_name, json.dumps(campus_scope, ensure_ascii=False),
             contact_label, contact_phone, now, now),
        )


def update_draft(
    guide_id: str, store_name: str, campus_scope: list[str], contact_label: str,
    contact_phone: str, draft_items: list[dict], now: float,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE clinic_guide_guides SET store_name = ?, campus_scope = ?, contact_label = ?,"
            " contact_phone = ?, draft_items = ?, revision = revision + 1, updated_at = ?"
            " WHERE guide_id = ?",
            (store_name, json.dumps(campus_scope, ensure_ascii=False), contact_label, contact_phone,
             json.dumps(draft_items, ensure_ascii=False), now, guide_id),
        )


def insert_version(
    guide_id: str, version: int, campus_scope: list[str], items: list[dict],
    confirmed_date: str, valid_until: str, contact_label: str, contact_phone: str,
    published_at: float,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO clinic_guide_versions"
            " (guide_id, version, state, campus_scope, items, confirmed_date, valid_until,"
            "  contact_label, contact_phone, published_at)"
            " VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)",
            (guide_id, version, json.dumps(campus_scope, ensure_ascii=False),
             json.dumps(items, ensure_ascii=False), confirmed_date, valid_until,
             contact_label, contact_phone, published_at),
        )


def set_active_version(guide_id: str, version: int | None, revision: int | None, now: float) -> None:
    with db.connect() as conn:
        if revision is None:
            conn.execute(
                "UPDATE clinic_guide_guides SET active_version = ?, updated_at = ? WHERE guide_id = ?",
                (version, now, guide_id),
            )
        else:
            conn.execute(
                "UPDATE clinic_guide_guides SET active_version = ?, revision = ?, updated_at = ?"
                " WHERE guide_id = ?", (version, revision, now, guide_id),
            )


def get_version(guide_id: str, version: int) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM clinic_guide_versions WHERE guide_id = ? AND version = ?",
            (guide_id, version),
        ).fetchone()


def latest_active_version(guide_id: str, current: int, today: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM clinic_guide_versions WHERE guide_id = ? AND version != ?"
            " AND state = 'active' AND confirmed_date <= ? AND valid_until >= ?"
            " ORDER BY version DESC LIMIT 1", (guide_id, current, today, today),
        ).fetchone()


def mark_withdrawn(guide_id: str, version: int, now: float) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE clinic_guide_versions SET state = 'withdrawn', withdrawn_at = ?"
            " WHERE guide_id = ? AND version = ?", (now, guide_id, version),
        )


def max_published_version(guide_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT MAX(version) AS n FROM clinic_guide_versions WHERE guide_id = ?", (guide_id,)
        ).fetchone()
    return row["n"] or 0


def list_versions(guide_id: str, limit: int, offset: int) -> tuple[list[sqlite3.Row], int]:
    with db.connect() as conn:
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM clinic_guide_versions WHERE guide_id = ?", (guide_id,)
        ).fetchone()["n"]
        rows = conn.execute(
            "SELECT * FROM clinic_guide_versions WHERE guide_id = ?"
            " ORDER BY version DESC LIMIT ? OFFSET ?", (guide_id, limit, offset),
        ).fetchall()
    return rows, total


def insert_event(event_id: str, store_id: str, version: int, result: str, now: float) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO clinic_guide_events (id, store_id, version, result, created_at)"
            " VALUES (?, ?, ?, ?, ?)", (event_id, store_id, version, result, now),
        )


def aggregate_stats(store_id: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT version, result, COUNT(*) AS count, MAX(created_at) AS last_at"
            " FROM clinic_guide_events WHERE store_id = ? GROUP BY version, result"
            " ORDER BY version DESC, result", (store_id,),
        ).fetchall()
