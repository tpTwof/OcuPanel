import json
import sqlite3

from core import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS vision_plans (
    id                     TEXT PRIMARY KEY,
    owner_id               TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    child_id               TEXT NOT NULL REFERENCES eye_children(id) ON DELETE CASCADE,
    request_id             TEXT NOT NULL,
    status                 TEXT NOT NULL,
    rule_version           TEXT NOT NULL,
    emergency_rule_version TEXT NOT NULL,
    consent_version        TEXT NOT NULL,
    consent_at             REAL NOT NULL,
    revision               INTEGER NOT NULL DEFAULT 1,
    basis_json             TEXT NOT NULL,
    activated_at           REAL,
    created_at             REAL NOT NULL,
    updated_at             REAL NOT NULL,
    UNIQUE (owner_id, request_id)
);
CREATE INDEX IF NOT EXISTS idx_vision_plans_owner_child
    ON vision_plans(owner_id, child_id, status);
CREATE INDEX IF NOT EXISTS idx_vision_plans_child
    ON vision_plans(child_id);

CREATE TABLE IF NOT EXISTS vision_plan_milestones (
    id           TEXT PRIMARY KEY,
    plan_id      TEXT NOT NULL REFERENCES vision_plans(id) ON DELETE CASCADE,
    owner_id     TEXT NOT NULL,
    seq          INTEGER NOT NULL,
    due_start    TEXT,
    due_end      TEXT,
    date_note    TEXT,
    visit_type   TEXT NOT NULL,
    bring_json   TEXT NOT NULL,
    ask_json     TEXT NOT NULL,
    watch_json   TEXT NOT NULL,
    basis_kind   TEXT NOT NULL,
    basis_ref    TEXT NOT NULL,
    status       TEXT NOT NULL,
    confirmed    INTEGER NOT NULL DEFAULT 0,
    done_exam_id TEXT,
    done_on      TEXT,
    skip_reason  TEXT,
    skip_note    TEXT,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL,
    UNIQUE (plan_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_vision_milestones_plan
    ON vision_plan_milestones(plan_id, status, due_start);

CREATE TABLE IF NOT EXISTS vision_plan_requests (
    owner_id       TEXT NOT NULL,
    request_key    TEXT NOT NULL,
    plan_id        TEXT,
    request_digest TEXT NOT NULL,
    expires_at     REAL NOT NULL,
    PRIMARY KEY (owner_id, request_key)
);
CREATE INDEX IF NOT EXISTS idx_vision_requests_expiry
    ON vision_plan_requests(expires_at);

CREATE TABLE IF NOT EXISTS vision_plan_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id     TEXT NOT NULL,
    plan_id      TEXT NOT NULL,
    milestone_id TEXT,
    action       TEXT NOT NULL,
    from_status  TEXT,
    to_status    TEXT,
    rule_version TEXT NOT NULL,
    created_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vision_events_plan
    ON vision_plan_events(plan_id, created_at);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    # 逐条执行：`executescript` 会隐式提交，破坏 init_db 里那层迁移事务。
    for statement in SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)


# ---------------------------------------------------------------------------
# 计划
# ---------------------------------------------------------------------------
def insert_plan(
    owner_id: str,
    plan_id: str,
    child_id: str,
    request_id: str,
    basis: dict,
    rule_version: str,
    emergency_rule_version: str,
    consent_version: str,
    now: float,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO vision_plans (id, owner_id, child_id, request_id, status, rule_version,"
            " emergency_rule_version, consent_version, consent_at, revision, basis_json, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, 1, ?, ?, ?)",
            (
                plan_id, owner_id, child_id, request_id, rule_version, emergency_rule_version,
                consent_version, now, json.dumps(basis, ensure_ascii=False), now, now,
            ),
        )


def insert_milestones(
    plan_id: str, owner_id: str, drafts: list[dict], now: float, start_seq: int = 1,
) -> list[str]:
    ids: list[str] = []
    with db.connect() as conn:
        for offset, draft in enumerate(drafts):
            milestone_id = db.new_id()
            ids.append(milestone_id)
            conn.execute(
                "INSERT INTO vision_plan_milestones (id, plan_id, owner_id, seq, due_start, due_end,"
                " date_note, visit_type, bring_json, ask_json, watch_json, basis_kind, basis_ref,"
                " status, confirmed, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
                (
                    milestone_id, plan_id, owner_id, start_seq + offset,
                    draft["due_start"].isoformat() if draft["due_start"] else None,
                    draft["due_end"].isoformat() if draft["due_end"] else None,
                    draft["date_note"], draft["visit_type"],
                    json.dumps(draft["bring"], ensure_ascii=False),
                    json.dumps(draft["ask"], ensure_ascii=False),
                    json.dumps(draft["watch"], ensure_ascii=False),
                    draft["basis_kind"], draft["basis_ref"], now, now,
                ),
            )
    return ids


def get_plan(owner_id: str, plan_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM vision_plans WHERE owner_id = ? AND id = ?", (owner_id, plan_id),
        ).fetchone()


def list_plans(owner_id: str, child_id: str, statuses: list[str]) -> list[sqlite3.Row]:
    query = "SELECT * FROM vision_plans WHERE owner_id = ? AND child_id = ?"
    args: list = [owner_id, child_id]
    if statuses:
        query += f" AND status IN ({','.join('?' * len(statuses))})"
        args += statuses
    with db.connect() as conn:
        return conn.execute(query + " ORDER BY updated_at DESC, id DESC", args).fetchall()


def active_plans(owner_id: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM vision_plans WHERE owner_id = ? AND status = 'active'", (owner_id,),
        ).fetchall()


def touch_plan(
    owner_id: str, plan_id: str, *, now: float, status: str | None = None,
    basis: dict | None = None, activate: bool = False, created: bool = False,
) -> None:
    sets = ["updated_at = ?"]
    args: list = [now]
    if not created:
        sets.append("revision = revision + 1")
    if status is not None:
        sets.append("status = ?")
        args.append(status)
    if basis is not None:
        sets.append("basis_json = ?")
        args.append(json.dumps(basis, ensure_ascii=False))
    if activate:
        sets.append("activated_at = ?")
        args.append(now)
    args += [owner_id, plan_id]
    with db.connect() as conn:
        conn.execute(f"UPDATE vision_plans SET {', '.join(sets)} WHERE owner_id = ? AND id = ?", args)


def delete_plan(owner_id: str, plan_id: str) -> bool:
    with db.connect() as conn:
        result = conn.execute("DELETE FROM vision_plans WHERE owner_id = ? AND id = ?", (owner_id, plan_id))
        return result.rowcount == 1


# ---------------------------------------------------------------------------
# 里程碑
# ---------------------------------------------------------------------------
def list_milestones(plan_id: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM vision_plan_milestones WHERE plan_id = ? ORDER BY seq", (plan_id,),
        ).fetchall()


def get_milestone(owner_id: str, plan_id: str, milestone_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM vision_plan_milestones WHERE owner_id = ? AND plan_id = ? AND id = ?",
            (owner_id, plan_id, milestone_id),
        ).fetchone()


def update_milestone(owner_id: str, milestone_id: str, fields: dict, now: float) -> None:
    if not fields:
        return
    sets = ", ".join(f"{name} = ?" for name in fields)
    args = list(fields.values()) + [now, owner_id, milestone_id]
    with db.connect() as conn:
        conn.execute(
            f"UPDATE vision_plan_milestones SET {sets}, updated_at = ? WHERE owner_id = ? AND id = ?",
            args,
        )


def supersede_pending(plan_id: str, owner_id: str, now: float, only_ids: list[str] | None = None) -> int:
    query = "UPDATE vision_plan_milestones SET status = 'superseded', updated_at = ?" \
            " WHERE plan_id = ? AND owner_id = ? AND status = 'pending'"
    args: list = [now, plan_id, owner_id]
    if only_ids:
        query += f" AND id IN ({','.join('?' * len(only_ids))})"
        args += only_ids
    with db.connect() as conn:
        return conn.execute(query, args).rowcount


# ---------------------------------------------------------------------------
# 引用与幂等
# ---------------------------------------------------------------------------
def existing_exam_ids(exam_ids: list[str]) -> set[str]:
    if not exam_ids:
        return set()
    placeholders = ",".join("?" * len(exam_ids))
    with db.connect() as conn:
        rows = conn.execute(f"SELECT id FROM eye_exams WHERE id IN ({placeholders})", exam_ids).fetchall()
    return {row["id"] for row in rows}


def expire_requests(now: float) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM vision_plan_requests WHERE expires_at <= ?", (now,))


def get_request(owner_id: str, request_key: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute(
            "SELECT plan_id, request_digest FROM vision_plan_requests"
            " WHERE owner_id = ? AND request_key = ?", (owner_id, request_key),
        ).fetchone()


def insert_request(owner_id: str, request_key: str, plan_id: str, digest: str, expires_at: float) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO vision_plan_requests (owner_id, request_key, plan_id, request_digest, expires_at)"
            " VALUES (?, ?, ?, ?, ?)", (owner_id, request_key, plan_id, digest, expires_at),
        )


def clear_request_plan(owner_id: str, plan_id: str) -> None:
    """删除计划后保留墓碑：同键重试返回 410，而不是凭空重建一份计划。"""
    with db.connect() as conn:
        conn.execute(
            "UPDATE vision_plan_requests SET plan_id = NULL WHERE owner_id = ? AND plan_id = ?",
            (owner_id, plan_id),
        )


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------
def insert_event(
    owner_id: str, plan_id: str, milestone_id: str | None, action: str,
    from_status: str | None, to_status: str | None, rule_version: str, now: float,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO vision_plan_events"
            " (owner_id, plan_id, milestone_id, action, from_status, to_status, rule_version, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (owner_id, plan_id, milestone_id, action, from_status, to_status, rule_version, now),
        )
