import json
import sqlite3

from core import db


def init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS visit_prep_sheets (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            role TEXT NOT NULL,
            notice_version TEXT NOT NULL,
            confirmed_at REAL NOT NULL,
            content TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS visit_prep_by_account
        ON visit_prep_sheets(user_id, updated_at DESC, id DESC)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS visit_prep_creations (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            request_key TEXT NOT NULL,
            sheet_id TEXT,
            request_digest TEXT,
            expires_at REAL NOT NULL,
            PRIMARY KEY (user_id, request_key)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS visit_prep_creation_expiry
        ON visit_prep_creations(expires_at)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS visit_prep_creation_sheet
        ON visit_prep_creations(user_id, sheet_id)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS visit_prep_cursor_key (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            secret BLOB NOT NULL
        )
    """)
    conn.execute("INSERT OR IGNORE INTO visit_prep_cursor_key VALUES (1, randomblob(32))")


def get_sheet(user_id: str, sheet_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT id, revision, created_at, updated_at, content, role FROM visit_prep_sheets"
            " WHERE user_id = ? AND id = ?", (user_id, sheet_id),
        ).fetchone()


def list_sheets(user_id: str, limit: int, before: tuple[float, str] | None) -> list[sqlite3.Row]:
    query = """
        SELECT id, revision, updated_at, json_extract(content, '$.title') AS title,
               json_extract(content, '$.subject_label') AS subject_label,
               json_extract(content, '$.location') AS location,
               json_extract(content, '$.appointment') AS appointment
        FROM visit_prep_sheets WHERE user_id = ?
    """
    args: tuple = (user_id,)
    if before is not None:
        query += " AND (updated_at, id) < (?, ?)"
        args += before
    with db.connect() as conn:
        return conn.execute(query + " ORDER BY updated_at DESC, id DESC LIMIT ?", (*args, limit)).fetchall()


def cursor_key() -> bytes:
    with db.connect() as conn:
        return conn.execute("SELECT secret FROM visit_prep_cursor_key WHERE id = 1").fetchone()["secret"]


def expire_creations(now: float) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM visit_prep_creations WHERE expires_at <= ?", (now,))


def get_creation(user_id: str, request_key: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT sheet_id, request_digest FROM visit_prep_creations WHERE user_id = ? AND request_key = ?",
            (user_id, request_key),
        ).fetchone()


def insert_sheet(
    user_id: str, sheet_id: str, content: dict, role: str, notice_version: str, now: float,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO visit_prep_sheets"
            " (user_id, id, revision, created_at, updated_at, role, notice_version, confirmed_at, content)"
            " VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)",
            (user_id, sheet_id, now, now, role, notice_version, now, json.dumps(content, ensure_ascii=False)),
        )


def insert_creation(user_id: str, request_key: str, sheet_id: str, digest: str, expires_at: float) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO visit_prep_creations (user_id, request_key, sheet_id, request_digest, expires_at)"
            " VALUES (?, ?, ?, ?, ?)", (user_id, request_key, sheet_id, digest, expires_at),
        )


def update_sheet(user_id: str, sheet_id: str, content: dict, now: float) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE visit_prep_sheets SET content = ?, revision = revision + 1, updated_at = ?"
            " WHERE user_id = ? AND id = ?", (json.dumps(content, ensure_ascii=False), now, user_id, sheet_id),
        )


def delete_sheet(user_id: str, sheet_id: str) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM visit_prep_sheets WHERE user_id = ? AND id = ?", (user_id, sheet_id))
        conn.execute(
            "UPDATE visit_prep_creations SET request_digest = NULL, sheet_id = NULL WHERE user_id = ? AND sheet_id = ?",
            (user_id, sheet_id),
        )
