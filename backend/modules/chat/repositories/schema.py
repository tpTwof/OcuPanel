"""患者记录的表结构、索引及存量库升级。"""

from __future__ import annotations

import sqlite3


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

CREATE TABLE IF NOT EXISTS care_reminders (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    due_text    TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    source_kind TEXT NOT NULL DEFAULT 'original_order',
    source_text TEXT NOT NULL DEFAULT '',
    material_id TEXT,
    material_line INTEGER,
    card_id TEXT,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS care_summaries (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    payload    TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS care_session_tags (
    session_id TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    tag        TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (session_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_care_session_tag_tag ON care_session_tags(tag, session_id);

CREATE TABLE IF NOT EXISTS care_events (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(session_id, version)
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

-- 停止回复：只做逻辑取消。generating -> cancelling -> cancelled/completed/failed。
-- 模型在途调用无法真正终止；cancel_requested 让提交链在模型返回后丢弃迟到结果。
CREATE TABLE IF NOT EXISTS care_turns (
    session_id       TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    client_message_id TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'generating',
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    updated_at       REAL NOT NULL,
    PRIMARY KEY (session_id, client_message_id)
);
CREATE INDEX IF NOT EXISTS idx_care_turn_session ON care_turns(session_id, updated_at);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    for statement in SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)
    reminder_columns = {row["name"] for row in conn.execute("PRAGMA table_info(care_reminders)")}
    for name, kind in (("material_id", "TEXT"), ("material_line", "INTEGER"), ("card_id", "TEXT")):
        if name not in reminder_columns:
            conn.execute(f"ALTER TABLE care_reminders ADD COLUMN {name} {kind}")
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
