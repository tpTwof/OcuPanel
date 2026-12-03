"""Durable local research jobs and their current execution attempt."""

import sqlite3

from core import db


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS fundus_research_jobs (
            id TEXT PRIMARY KEY,
            attachment_id TEXT NOT NULL REFERENCES file_fundus_reviews(attachment_id) ON DELETE CASCADE,
            reviewed_at REAL NOT NULL,
            image_sha256 TEXT NOT NULL,
            task TEXT NOT NULL,
            task_version TEXT NOT NULL,
            model_revision TEXT NOT NULL,
            preprocess_version TEXT NOT NULL,
            status TEXT NOT NULL,
            reason TEXT,
            score REAL,
            attempt INTEGER NOT NULL DEFAULT 0,
            lease_until REAL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            UNIQUE (attachment_id, reviewed_at, task_version, model_revision, preprocess_version)
        );
        CREATE INDEX IF NOT EXISTS fundus_research_queue
            ON fundus_research_jobs(status, created_at);
        CREATE TRIGGER IF NOT EXISTS invalidate_fundus_research_jobs
        AFTER UPDATE OF started_at ON file_fundus_reviews
        WHEN NEW.started_at != OLD.started_at
        BEGIN
            DELETE FROM fundus_research_jobs WHERE attachment_id = OLD.attachment_id;
        END;
    """)


def find(attachment_id: str, reviewed_at: float, task_version: str,
         model_revision: str, preprocess_version: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            """SELECT * FROM fundus_research_jobs WHERE attachment_id = ? AND reviewed_at = ?
               AND task_version = ? AND model_revision = ? AND preprocess_version = ?""",
            (attachment_id, reviewed_at, task_version, model_revision, preprocess_version),
        ).fetchone()


def chat_job(job_id: str, user_id: str, session_id: str, attachment_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            """SELECT j.status, j.reason, j.reviewed_at, j.score, j.task, j.task_version,
                      j.model_revision, j.preprocess_version FROM fundus_research_jobs j
               JOIN file_attachments a ON a.attachment_id = j.attachment_id
               WHERE j.id = ? AND a.owner_user_id = ? AND a.session_id = ? AND a.attachment_id = ?""",
            (job_id, user_id, session_id, attachment_id),
        ).fetchone()


def create(job_id: str, attachment_id: str, reviewed_at: float, image_sha256: str,
           task: str, task_version: str, model_revision: str, preprocess_version: str,
           status: str, reason: str | None, now: float) -> None:
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO fundus_research_jobs
               (id, attachment_id, reviewed_at, image_sha256, task, task_version, model_revision,
                preprocess_version, status, reason, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (job_id, attachment_id, reviewed_at, image_sha256, task, task_version, model_revision,
             preprocess_version, status, reason, now, now),
        )


def retry(job_id: str, now: float) -> None:
    with db.connect() as conn:
        conn.execute(
            """UPDATE fundus_research_jobs SET status = 'queued', reason = NULL, updated_at = ?
               WHERE id = ? AND status = 'failed'""",
            (now, job_id),
        )


def claim(now: float, lease_until: float, task_version: str, model_revision: str,
          preprocess_version: str) -> dict | None:
    # SQLite serializes this statement across worker processes.
    with db.transaction() as conn:
        job = conn.execute(
            """UPDATE fundus_research_jobs SET status = 'running', attempt = attempt + 1,
                   lease_until = ?, updated_at = ?
               WHERE id = (
                   SELECT id FROM fundus_research_jobs
                   WHERE task_version = ? AND model_revision = ? AND preprocess_version = ?
                   AND (status = 'queued' OR (status = 'running' AND lease_until <= ?))
                   ORDER BY created_at, id LIMIT 1
               ) RETURNING *""",
            (lease_until, now, task_version, model_revision, preprocess_version, now),
        ).fetchone()
        if job is None:
            return None
        attachment = conn.execute(
            "SELECT owner_user_id, session_id FROM file_attachments WHERE attachment_id = ?",
            (job["attachment_id"],),
        ).fetchone()
        return {**dict(job), **dict(attachment)}


def finish(job_id: str, attempt: int, status: str, reason: str | None,
           score: float | None, now: float) -> None:
    with db.connect() as conn:
        conn.execute(
            """UPDATE fundus_research_jobs SET status = ?, reason = ?, score = ?,
                   lease_until = NULL, updated_at = ?
               WHERE id = ? AND status = 'running' AND attempt = ? AND lease_until > ?""",
            (status, reason, score, now, job_id, attempt, now),
        )


def discard(job_id: str, attempt: int) -> None:
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM fundus_research_jobs WHERE id = ? AND status = 'running' AND attempt = ?",
            (job_id, attempt),
        )
