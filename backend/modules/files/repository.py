"""文件与附件数据访问：原文、机器识别结果、确认文字三者分字段保存。

关联问询会话/账号的表全部 ON DELETE CASCADE；删除与过期清理同时清掉原始字节、
识别结果与确认记录。日志与 SQL 不回显文件内容。
"""

from __future__ import annotations

import json
import sqlite3

from core import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS file_attachments (
    attachment_id   TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL REFERENCES care_sessions(id) ON DELETE CASCADE,
    owner_user_id   TEXT REFERENCES users(id) ON DELETE CASCADE,
    guest_key_hash  TEXT,
    file_name       TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    page_count      INTEGER NOT NULL,
    status          TEXT NOT NULL,
    attempt         INTEGER NOT NULL DEFAULT 0,
    file_blob       BLOB NOT NULL,
    original_pages  TEXT NOT NULL DEFAULT '[]',
    recognized_pages TEXT NOT NULL DEFAULT '[]',
    issues          TEXT NOT NULL DEFAULT '[]',
    extracted_at    REAL,
    retention_until TEXT NOT NULL,
    confirm_token   TEXT,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS file_attachment_session ON file_attachments(session_id);
CREATE INDEX IF NOT EXISTS file_attachment_owner ON file_attachments(owner_user_id, created_at);
CREATE INDEX IF NOT EXISTS file_attachment_guest ON file_attachments(guest_key_hash, created_at);
CREATE INDEX IF NOT EXISTS file_attachment_retention ON file_attachments(retention_until);

CREATE TABLE IF NOT EXISTS file_fundus_reviews (
    attachment_id TEXT PRIMARY KEY REFERENCES file_attachments(attachment_id) ON DELETE CASCADE,
    image_sha256 TEXT NOT NULL,
    image_type TEXT NOT NULL,
    quality TEXT,
    eligible INTEGER,
    started_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS file_fundus_research_results (
    attachment_id TEXT PRIMARY KEY REFERENCES file_fundus_reviews(attachment_id) ON DELETE CASCADE,
    reviewed_at REAL NOT NULL,
    model_revision TEXT NOT NULL,
    task_version TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    score REAL
);

CREATE TABLE IF NOT EXISTS file_confirmations (
    id             TEXT PRIMARY KEY,
    attachment_id  TEXT NOT NULL REFERENCES file_attachments(attachment_id) ON DELETE CASCADE,
    page           INTEGER NOT NULL,
    line           INTEGER NOT NULL,
    original_text  TEXT NOT NULL,
    confirmed_text TEXT NOT NULL,
    confirmed_at   REAL NOT NULL,
    client_token   TEXT,
    UNIQUE (attachment_id, page, line),
    UNIQUE (attachment_id, client_token)
);
CREATE INDEX IF NOT EXISTS file_confirmation_attachment ON file_confirmations(attachment_id);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def get_session(session_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT id, user_id, guest_key_hash, status FROM care_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()


def insert_attachment(
    *, attachment_id: str, session_id: str, owner_user_id: str | None, guest_key_hash: str | None,
    file_name: str, size_bytes: int, page_count: int, status: str, attempt: int,
    file_blob: bytes, original_pages: list[dict], recognized_pages: list[dict],
    issues: list[dict], extracted_at: float | None, retention_until: str, now: float,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO file_attachments"
            " (attachment_id, session_id, owner_user_id, guest_key_hash, file_name, size_bytes,"
            "  page_count, status, attempt, file_blob, original_pages, recognized_pages, issues,"
            "  extracted_at, retention_until, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (attachment_id, session_id, owner_user_id, guest_key_hash, file_name, size_bytes,
             page_count, status, attempt, file_blob,
             json.dumps(original_pages, ensure_ascii=False),
             json.dumps(recognized_pages, ensure_ascii=False),
             json.dumps(issues, ensure_ascii=False),
             extracted_at, retention_until, now, now),
        )


def list_session_attachments(session_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT attachment_id, file_name, size_bytes FROM file_attachments "
            "WHERE session_id = ? ORDER BY created_at, rowid", (session_id,),
        )
        return [dict(row) for row in rows]


def get_attachment(attachment_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM file_attachments WHERE attachment_id = ?", (attachment_id,)
        ).fetchone()


def save_fundus_review(attachment_id: str, image_sha256: str, image_type: str,
                       quality: str | None, eligible: bool | None, started_at: float) -> None:
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO file_fundus_reviews
               (attachment_id, image_sha256, image_type, quality, eligible, started_at)
               SELECT attachment_id, ?, ?, ?, ?, ? FROM file_attachments WHERE attachment_id = ?
               ON CONFLICT(attachment_id) DO UPDATE SET
                   image_sha256=excluded.image_sha256, image_type=excluded.image_type,
                   quality=excluded.quality, eligible=excluded.eligible, started_at=excluded.started_at
               WHERE excluded.started_at >= file_fundus_reviews.started_at""",
            (image_sha256, image_type, quality, eligible, started_at, attachment_id),
        )
        conn.execute(
            """DELETE FROM file_fundus_research_results WHERE attachment_id = ? AND reviewed_at !=
               (SELECT started_at FROM file_fundus_reviews WHERE attachment_id = ?)""",
            (attachment_id, attachment_id),
        )


def get_fundus_review(attachment_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM file_fundus_reviews WHERE attachment_id = ?", (attachment_id,),
        ).fetchone()


def save_fundus_research_result(attachment_id: str, reviewed_at: float, model_revision: str,
                                task_version: str, status: str, reason: str | None, score: float | None) -> None:
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO file_fundus_research_results
               (attachment_id, reviewed_at, model_revision, task_version, status, reason, score)
               SELECT attachment_id, started_at, ?, ?, ?, ?, ? FROM file_fundus_reviews
               WHERE attachment_id = ? AND started_at = ? AND eligible = 1
               ON CONFLICT(attachment_id) DO UPDATE SET reviewed_at=excluded.reviewed_at,
                   model_revision=excluded.model_revision, task_version=excluded.task_version,
                   status=excluded.status, reason=excluded.reason, score=excluded.score""",
            (model_revision, task_version, status, reason, score, attachment_id, reviewed_at),
        )


def update_extraction(
    attachment_id: str, status: str, attempt: int, recognized_pages: list[dict],
    issues: list[dict], extracted_at: float, now: float,
) -> None:
    """重试只覆盖识别结果，original_pages / file_blob 始终保留。"""
    with db.connect() as conn:
        conn.execute(
            "UPDATE file_attachments SET status = ?, attempt = ?, recognized_pages = ?, issues = ?,"
            " extracted_at = ?, updated_at = ? WHERE attachment_id = ?",
            (status, attempt, json.dumps(recognized_pages, ensure_ascii=False),
             json.dumps(issues, ensure_ascii=False), extracted_at, now, attachment_id),
        )


def get_confirmation_by_token(attachment_id: str, client_token: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM file_confirmations WHERE attachment_id = ? AND client_token = ?"
            " ORDER BY page, line", (attachment_id, client_token),
        ).fetchall()


def save_confirmations(
    attachment_id: str, lines: list[tuple[int, int, str, str, float]], client_token: str | None,
) -> None:
    with db.connect() as conn:
        for page, line, original_text, confirmed_text, confirmed_at in lines:
            conn.execute(
                "INSERT INTO file_confirmations"
                " (id, attachment_id, page, line, original_text, confirmed_text, confirmed_at, client_token)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (db.new_id(), attachment_id, page, line, original_text, confirmed_text,
                 confirmed_at, client_token),
            )


def set_status(attachment_id: str, status: str, now: float) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE file_attachments SET status = ?, updated_at = ? WHERE attachment_id = ?",
            (status, now, attachment_id),
        )


def confirmed_lines(attachment_id: str) -> list[sqlite3.Row]:
    """下游模型/规则唯一的输入来源：只含患者逐项确认过的文字。"""
    with db.connect() as conn:
        return conn.execute(
            "SELECT page, line, original_text, confirmed_text, confirmed_at"
            " FROM file_confirmations WHERE attachment_id = ? ORDER BY page, line",
            (attachment_id,),
        ).fetchall()


def delete_attachment(attachment_id: str) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM file_attachments WHERE attachment_id = ?", (attachment_id,))


def purge_expired(today: str) -> int:
    """到期删除原始字节、识别结果与确认记录（确认记录由 FK 级联）。"""
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM file_attachments WHERE retention_until <= ?", (today,))
        return cur.rowcount or 0
