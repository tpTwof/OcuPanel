from __future__ import annotations

import sqlite3

from core import db

from .schemas import Child, ChildOverview, Exam, ExamFields, LatestExam

def init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS eye_children (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            request_id TEXT NOT NULL,
            nickname TEXT NOT NULL,
            consent_version TEXT NOT NULL,
            consent_at REAL NOT NULL,
            UNIQUE (owner_id, request_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS eye_exams (
            id TEXT PRIMARY KEY,
            child_id TEXT NOT NULL REFERENCES eye_children(id) ON DELETE CASCADE,
            request_id TEXT NOT NULL,
            form_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL DEFAULT 0,
            revision INTEGER NOT NULL DEFAULT 1,
            UNIQUE (child_id, request_id)
        )
    """)
    _add_exam_columns(conn)

    init_archive_schema(conn)


def _add_exam_columns(conn: sqlite3.Connection) -> None:
    """给旧库补上编辑能力的两列：只加列，不重建被外键引用的表。

    沿用 `core/db.py` 的列存在性检查写法；两列都非空且带过渡默认值，
    因此旧库补列不会失败。回填语句可重复执行：`created_at` 来自
    `db.now()`，不可能等于 0，所以 `updated_at = 0` 只会命中刚补列的存量行。
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(eye_exams)")}
    if "updated_at" not in columns:
        conn.execute("ALTER TABLE eye_exams ADD COLUMN updated_at REAL NOT NULL DEFAULT 0")
    if "revision" not in columns:
        conn.execute("ALTER TABLE eye_exams ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
    conn.execute("UPDATE eye_exams SET updated_at = created_at WHERE updated_at = 0")


CHILD_COLUMNS = "id, nickname, consent_version, consent_at"
EXAM_COLUMNS = "id, form_json, created_at, updated_at, revision"


def list_children(owner_id: str) -> list[Child]:
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT {CHILD_COLUMNS} FROM eye_children WHERE owner_id = ? ORDER BY consent_at, id",
            (owner_id,),
        ).fetchall()
    return [Child(**dict(row)) for row in rows]


def get_child(owner_id: str, child_id: str) -> Child | None:
    with db.connect() as conn:
        row = conn.execute(
            f"SELECT {CHILD_COLUMNS} FROM eye_children WHERE owner_id = ? AND id = ?",
            (owner_id, child_id),
        ).fetchone()
    return Child(**dict(row)) if row else None


def add_child(owner_id: str, request_id: str, nickname: str, consent_version: str) -> Child:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO eye_children"
            " (id, owner_id, request_id, nickname, consent_version, consent_at)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (owner_id, request_id) DO NOTHING",
            (db.new_id(), owner_id, request_id, nickname, consent_version, db.now()),
        )
        row = conn.execute(
            f"SELECT {CHILD_COLUMNS} FROM eye_children WHERE owner_id = ? AND request_id = ?",
            (owner_id, request_id),
        ).fetchone()
    return Child(**dict(row))


def delete_child(owner_id: str, child_id: str) -> bool:
    with db.connect() as conn:
        result = conn.execute(
            "DELETE FROM eye_children WHERE owner_id = ? AND id = ?", (owner_id, child_id),
        )
        return result.rowcount == 1


def exam_from_row(row: sqlite3.Row) -> Exam:
    form = ExamFields.model_validate_json(row["form_json"])
    return Exam(
        id=row["id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        revision=row["revision"],
        **form.model_dump(),
    )


def list_exams(child_id: str) -> list[Exam]:
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT {EXAM_COLUMNS} FROM eye_exams WHERE child_id = ?", (child_id,),
        ).fetchall()
    return [exam_from_row(row) for row in rows]


def get_exam(child_id: str, exam_id: str) -> Exam | None:
    """按孩子取一条记录。`child_id` 是过滤条件，别人的 `exam_id` 查不到就是查不到。"""
    with db.connect() as conn:
        row = conn.execute(
            f"SELECT {EXAM_COLUMNS} FROM eye_exams WHERE child_id = ? AND id = ?",
            (child_id, exam_id),
        ).fetchone()
    return exam_from_row(row) if row else None


def add_exam(child_id: str, request_id: str, form: ExamFields) -> Exam:
    ts = db.now()
    with db.connect() as conn:
        # 显式列名：表一旦再加列，位置式 INSERT 会立刻报「columns but values」。
        conn.execute(
            "INSERT INTO eye_exams"
            " (id, child_id, request_id, form_json, created_at, updated_at, revision)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (child_id, request_id) DO NOTHING",
            (db.new_id(), child_id, request_id, form.model_dump_json(), ts, ts, 1),
        )
        row = conn.execute(
            f"SELECT {EXAM_COLUMNS} FROM eye_exams WHERE child_id = ? AND request_id = ?",
            (child_id, request_id),
        ).fetchone()
    return exam_from_row(row)


def update_exam(
    child_id: str, exam_id: str, expected_revision: int, form: ExamFields, updated_at: float,
    *, archive_data: RecordData | None = None,
) -> Exam | None:
    """条件更新一条记录；`WHERE revision = ?` 让「比较-写入」在同一个事务内原子完成。

    返回受影响行数为 0 时表示版本已在别处前进（并发窗口），调用方按 409 处理。
    """

    before = get_exam(child_id, exam_id)
    if before is None or before.revision != expected_revision:
        return None
    with db.connect() as conn:
        result = conn.execute(
            "UPDATE eye_exams SET form_json = ?, updated_at = ?, revision = revision + 1"
            " WHERE id = ? AND child_id = ? AND revision = ?",
            (form.model_dump_json(), updated_at, exam_id, child_id, expected_revision),
        )
        if result.rowcount != 1:
            return None
        row = conn.execute(
            f"SELECT {EXAM_COLUMNS} FROM eye_exams WHERE child_id = ? AND id = ?",
            (child_id, exam_id),
        ).fetchone()
        after = exam_from_row(row)
        remember_shared_revision(before, after, archive_data)
        return after


def delete_exam(child_id: str, exam_id: str) -> bool:

    with db.connect() as conn:
        row = conn.execute("""
            DELETE FROM eye_exams WHERE child_id = ? AND id = ?
            RETURNING request_id, (SELECT owner_id FROM eye_children WHERE id = ?) AS owner_id
        """, (child_id, exam_id, child_id)).fetchone()
        if row is None:
            return False
        remember_growth_deletion(child_id, exam_id, row["owner_id"], row["request_id"])
        return True


def overview(owner_id: str) -> list[ChildOverview]:
    """多孩子总览：查询时由两张表现算，不落统计表、不写缓存、不写访问日志。

    两次查询（孩子、该账号全部检查记录）后在内存里聚合，避免按孩子逐条查的 N+1。
    `review` 与 `exam_date` 存在 `form_json` 里，因此计数无法只靠 SQL 聚合。
    """
    with db.connect() as conn:
        children = conn.execute(
            "SELECT id, nickname FROM eye_children WHERE owner_id = ? ORDER BY consent_at, id",
            (owner_id,),
        ).fetchall()
        exams = conn.execute(
            f"SELECT e.child_id, e.id, e.form_json, e.created_at, e.updated_at, e.revision"
            f" FROM eye_exams e JOIN eye_children c ON c.id = e.child_id"
            f" WHERE c.owner_id = ?",
            (owner_id,),
        ).fetchall()
    grouped: dict[str, list[Exam]] = {child["id"]: [] for child in children}
    for row in exams:
        grouped[row["child_id"]].append(exam_from_row(row))
    return [_child_overview(child, grouped[child["id"]]) for child in children]


def _child_overview(child: sqlite3.Row, records: list[Exam]) -> ChildOverview:
    dated = [record for record in records if record.exam_date is not None]
    latest = None
    if dated:
        newest = max(dated, key=lambda record: (record.exam_date, record.created_at, record.id))
        latest = LatestExam(
            exam_date=newest.exam_date, project=newest.project, source=newest.source,
        )
    # 待核对项：核对状态不是「已核对」，或根本没有日期的记录都要家长再看一眼。
    pending = sum(
        1 for record in records if record.review != "confirmed" or record.exam_date is None
    )
    return ChildOverview(
        id=child["id"],
        nickname=child["nickname"],
        record_count=len(records),
        latest_exam=latest,
        pending_count=pending,
        last_updated_at=max((record.updated_at for record in records), default=None),
    )

# ---------------------------------------------------------------------------
# 儿童视力随访计划（原 modules/child_vision/repository.py）
# ---------------------------------------------------------------------------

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


def init_plan_schema(conn: sqlite3.Connection) -> None:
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

# ---------------------------------------------------------------------------
# 眼健康档案（原 modules/eye_records/archive_repository.py）
# ---------------------------------------------------------------------------

import json
import sqlite3
from datetime import UTC, datetime

from core import db

from .schemas import (
    ORDERED_EYES, ORDERED_METRICS, DateStatus, Measurement, Member, Record, RecordData, RecordSource,
    Revision, TimelineItem,
)

SHARED_PROJECTS = frozenset({"acuity", "refraction", "axial_length"})


def init_archive_schema(conn: sqlite3.Connection) -> None:
    statements = (
        """CREATE TABLE IF NOT EXISTS eye_archive_self_members (
            owner_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            nickname TEXT NOT NULL,
            consent_version TEXT NOT NULL,
            consent_at REAL NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS eye_archive_records (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            self_owner_id TEXT REFERENCES eye_archive_self_members(owner_id) ON DELETE CASCADE,
            child_id TEXT REFERENCES eye_children(id) ON DELETE CASCADE,
            data TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            revision INTEGER NOT NULL,
            CHECK ((child_id IS NULL AND self_owner_id IS NOT NULL AND self_owner_id = owner_id)
                   OR (child_id IS NOT NULL AND self_owner_id IS NULL))
        )""",
        """CREATE INDEX IF NOT EXISTS eye_archive_record_scope
            ON eye_archive_records(owner_id, child_id, json_extract(data, '$.exam_date'), created_at, id)""",
        """CREATE TABLE IF NOT EXISTS eye_archive_exam_details (
            exam_id TEXT PRIMARY KEY REFERENCES eye_exams(id) ON DELETE CASCADE,
            annotations TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS eye_archive_revisions (
            exam_id TEXT REFERENCES eye_exams(id) ON DELETE CASCADE,
            archive_id TEXT REFERENCES eye_archive_records(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            updated_at REAL NOT NULL,
            data TEXT NOT NULL,
            CHECK ((exam_id IS NULL) != (archive_id IS NULL)),
            UNIQUE (exam_id, revision),
            UNIQUE (archive_id, revision)
        )""",
        """CREATE TABLE IF NOT EXISTS eye_archive_requests (
            owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            member_id TEXT NOT NULL,
            child_id TEXT REFERENCES eye_children(id) ON DELETE CASCADE,
            channel TEXT NOT NULL CHECK (channel IN ('archive', 'growth')),
            request_id TEXT NOT NULL,
            record_id TEXT,
            fingerprint TEXT,
            deleted INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (owner_id, member_id, channel, request_id),
            CHECK ((child_id IS NULL AND member_id = 'self')
                   OR (child_id IS NOT NULL AND member_id = child_id))
        )""",
        """CREATE INDEX IF NOT EXISTS eye_archive_requests_record
            ON eye_archive_requests(owner_id, member_id, record_id)""",
        """CREATE TABLE IF NOT EXISTS eye_archive_cursor_key (
            id INTEGER PRIMARY KEY CHECK (id = 1), secret BLOB NOT NULL
        )""",
    )
    for statement in statements:
        conn.execute(statement)
    conn.execute("INSERT OR IGNORE INTO eye_archive_cursor_key VALUES (1, randomblob(32))")


def _utc(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def self_member(owner_id: str) -> Member:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT nickname, consent_version, consent_at FROM eye_archive_self_members WHERE owner_id = ?",
            (owner_id,),
        ).fetchone()
    if row is None:
        return Member(id="self", kind="self", nickname="本人")
    return Member(id="self", kind="self", nickname=row["nickname"],
                  consent_version=row["consent_version"], consent_at=_utc(row["consent_at"]))


def enable_self(owner_id: str, nickname: str, consent_version: str) -> Member:
    with db.connect() as conn:
        conn.execute("""
            INSERT INTO eye_archive_self_members (owner_id, nickname, consent_version, consent_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (owner_id) DO UPDATE SET nickname = excluded.nickname,
                consent_at = CASE WHEN consent_version = excluded.consent_version
                                  THEN consent_at ELSE excluded.consent_at END,
                consent_version = excluded.consent_version
        """, (owner_id, nickname, consent_version, db.now()))
    return self_member(owner_id)


def cursor_key() -> bytes:
    with db.connect() as conn:
        return conn.execute("SELECT secret FROM eye_archive_cursor_key WHERE id = 1").fetchone()["secret"]


def _timeline_query(owner_id: str, member_id: str, status: DateStatus) -> tuple[str, tuple]:
    personal = member_id == "self"
    args: tuple = (owner_id, None if personal else member_id)
    query = """
        SELECT id, revision, created_at, json_extract(data, '$.project') AS project,
               json_extract(data, '$.project_label') AS project_label, json_extract(data, '$.exam_date') AS exam_date,
               json_extract(data, '$.source.type') AS source_type, json_extract(data, '$.source.name') AS source_name,
               json_extract(data, '$.review') AS review
        FROM eye_archive_records WHERE owner_id = ? AND child_id IS ?
    """
    if not personal:
        query += """
            UNION ALL
            SELECT e.id, e.revision, e.created_at, json_extract(form_json, '$.project'), NULL,
                   json_extract(form_json, '$.exam_date'), json_extract(form_json, '$.source'),
                   json_extract(form_json, '$.source_name'),
                   CASE WHEN json_extract(annotations, '$.review_pending') = 1
                       AND json_extract(form_json, '$.review') = 'confirmed' THEN 'pending'
                       ELSE json_extract(form_json, '$.review') END
            FROM eye_exams e JOIN eye_children c ON c.id = e.child_id
            LEFT JOIN eye_archive_exam_details d ON d.exam_id = e.id
            WHERE c.owner_id = ? AND e.child_id = ?
        """
        args += (owner_id, member_id)
    date_filter = "IS NOT NULL" if status == "dated" else "IS NULL"
    return f"SELECT * FROM ({query}) WHERE exam_date {date_filter}", args


def timeline_position(owner_id: str, member_id: str, status: DateStatus, record_id: str) -> tuple[str, float, str] | None:
    query, args = _timeline_query(owner_id, member_id, status)
    with db.connect() as conn:
        row = conn.execute(query + " AND id = ?", (*args, record_id)).fetchone()
    return (row["exam_date"] or "", row["created_at"], row["id"]) if row else None


def timeline(owner_id: str, member_id: str, status: DateStatus, limit: int,
             before: tuple[str, float, str] | None) -> list[TimelineItem]:
    query, args = _timeline_query(owner_id, member_id, status)
    if before is not None:
        query += " AND (COALESCE(exam_date, ''), created_at, id) < (?, ?, ?)"
        args += before
    query += " ORDER BY exam_date DESC, created_at DESC, id DESC LIMIT ?"
    with db.connect() as conn:
        rows = conn.execute(query, (*args, limit)).fetchall()
    return [TimelineItem.model_validate(dict(row) | {"created_at": _utc(row["created_at"])}) for row in rows]


def _legacy_unit(exam: Exam, metric: str) -> str | None:
    if exam.project != "refraction" or exam.unit is None:
        return exam.unit
    units = exam.unit.strip().casefold()
    if metric == "axis":
        return "°" if units in {"°", "d、°", "球镜、柱镜 d，轴位 °"} else None
    return "D" if units in {"d", "d、°", "球镜、柱镜 d，轴位 °"} else None


def _shared_record(exam: Exam, annotations: dict) -> Record:
    fields = annotations.get("values", {})
    values = []
    for eye, numbers in exam.eyes.items():
        for metric, raw_value in numbers.model_dump(exclude_none=True).items():
            extra = fields.get(f"{eye}:{metric}", {})
            values.append(Measurement(
                eye=eye, metric=metric, raw_value=extra.get("prefix", "") + raw_value + extra.get("suffix", ""),
                unit=extra.get("unit", _legacy_unit(exam, metric)), source_line=extra.get("source_line"),
            ))
    values.sort(key=lambda item: (ORDERED_EYES.index(item.eye), ORDERED_METRICS.index(item.metric)))
    return Record(
        id=exam.id, revision=exam.revision, created_at=_utc(exam.created_at), updated_at=_utc(exam.updated_at),
        data=RecordData(
            project=exam.project, exam_date=exam.exam_date, exam_time=annotations.get("exam_time"),
            source=RecordSource(type=exam.source, name=exam.source_name, text=exam.source_text,
                                entry_mode=annotations.get("entry_mode", "legacy")),
            review="pending" if annotations.get("review_pending") and exam.review == "confirmed" else exam.review,
            method=exam.method, unit_note=annotations.get("unit_note", exam.unit), correction=exam.correction,
            cycloplegia=exam.cycloplegia, measurements=values,
        ),
    )


def growth_fields(data: RecordData) -> ExamFields:
    eyes: dict[str, dict[str, str]] = {}
    units = []
    for value in data.measurements:
        eyes.setdefault(value.eye, {})[value.metric] = value.raw_value
        if value.unit and value.unit not in units:
            units.append(value.unit)
    units_text = "、".join(units)
    return ExamFields(
        project=data.project, source=data.source.type, source_name=data.source.name, source_text=data.source.text,
        exam_date=data.exam_date, review=data.review, unit=data.unit_note or (units_text if 0 < len(units_text) <= 100 else None),
        method=data.method, correction=data.correction, cycloplegia=data.cycloplegia, eyes=eyes,
    )


def save_annotations(exam_id: str, data: RecordData) -> None:
    fields = {}
    for item in data.measurements:
        raw = item.raw_value
        fields[f"{item.eye}:{item.metric}"] = {
            "unit": item.unit, "source_line": item.source_line,
            "prefix": raw[:len(raw) - len(raw.lstrip())], "suffix": raw[len(raw.rstrip()):],
        }
    _write_annotations(exam_id, {
        "entry_mode": data.source.entry_mode, "exam_time": data.exam_time, "unit_note": data.unit_note,
        "values": fields,
    })


def _write_annotations(exam_id: str, annotations: dict) -> None:
    with db.connect() as conn:
        conn.execute("""
            INSERT INTO eye_archive_exam_details (exam_id, annotations) VALUES (?, ?)
            ON CONFLICT (exam_id) DO UPDATE SET annotations = excluded.annotations
        """, (exam_id, json.dumps(annotations, ensure_ascii=False)))


def _get_annotations(exam_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT annotations FROM eye_archive_exam_details WHERE exam_id = ?", (exam_id,),
        ).fetchone()
    return json.loads(row["annotations"]) if row else {}


def remember_shared_revision(before: Exam, after: Exam, archive_data: RecordData | None) -> None:
    annotations = _get_annotations(before.id)
    append_revision(_shared_record(before, annotations), shared=True)
    if archive_data is not None:
        save_annotations(after.id, archive_data)
        return

    original_changed = before.source_text != after.source_text
    if original_changed:
        annotations["entry_mode"] = "legacy"
    if original_changed or before.exam_date != after.exam_date:
        annotations["exam_time"] = None
    unit_changed = before.unit != after.unit
    if unit_changed:
        annotations.pop("unit_note", None)
    fields = annotations.get("values", {})
    kept = {}
    needs_review = bool(annotations.get("review_pending"))
    for eye, numbers in after.eyes.items():
        previous_values = before.eyes.get(eye)
        for metric, raw_value in numbers.model_dump(exclude_none=True).items():
            key = f"{eye}:{metric}"
            same_value = previous_values is not None and getattr(previous_values, metric) == raw_value
            details = dict(fields.get(key, {})) if same_value else {}
            if original_changed or not same_value:
                details.pop("source_line", None)
                needs_review = True
            if unit_changed:
                details["unit"] = None
            if details:
                kept[key] = details
    annotations["values"] = kept
    annotations["review_pending"] = needs_review and bool(after.eyes)
    _write_annotations(after.id, annotations)


def records(owner_id: str, member_id: str, ids: list[str]) -> dict[str, tuple[Record, bool]]:
    params = ",".join("?" for _ in ids)
    child_id = None if member_id == "self" else member_id
    found = {}
    with db.connect() as conn:
        for row in conn.execute(f"""
            SELECT id, data, created_at, updated_at, revision FROM eye_archive_records
            WHERE owner_id = ? AND child_id IS ? AND id IN ({params})
        """, (owner_id, child_id, *ids)):
            found[row["id"]] = (Record(
                id=row["id"], revision=row["revision"], created_at=_utc(row["created_at"]),
                updated_at=_utc(row["updated_at"]), data=RecordData.model_validate_json(row["data"]),
            ), False)
        if child_id is not None:
            for row in conn.execute(f"""
                SELECT e.id, e.form_json, e.created_at, e.updated_at, e.revision, d.annotations
                FROM eye_exams e JOIN eye_children c ON c.id = e.child_id
                LEFT JOIN eye_archive_exam_details d ON d.exam_id = e.id
                WHERE c.owner_id = ? AND e.child_id = ? AND e.id IN ({params})
            """, (owner_id, child_id, *ids)):
                found[row["id"]] = (_shared_record(exam_from_row(row), json.loads(row["annotations"] or "{}")), True)
    return found


def add_record(owner_id: str, member_id: str, data: RecordData) -> Record:
    if member_id != "self" and data.project in SHARED_PROJECTS:
        exam = add_exam(member_id, db.new_id(), growth_fields(data))
        save_annotations(exam.id, data)
        return _shared_record(exam, _get_annotations(exam.id))

    record_id, now = db.new_id(), db.now()
    self_id, child_id = (owner_id, None) if member_id == "self" else (None, member_id)
    with db.connect() as conn:
        conn.execute("""
            INSERT INTO eye_archive_records (id, owner_id, self_owner_id, child_id, data, created_at, updated_at, revision)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        """, (record_id, owner_id, self_id, child_id, data.model_dump_json(), now, now))
    return Record(id=record_id, revision=1, data=data, created_at=_utc(now), updated_at=_utc(now))


def append_revision(record: Record, *, shared: bool) -> None:
    exam_id, archive_id = (record.id, None) if shared else (None, record.id)
    with db.connect() as conn:
        conn.execute("""
            INSERT INTO eye_archive_revisions (exam_id, archive_id, revision, updated_at, data) VALUES (?, ?, ?, ?, ?)
        """, (exam_id, archive_id, record.revision, record.updated_at.timestamp(), record.data.model_dump_json()))


def history(record_id: str, *, shared: bool) -> list[Revision]:
    foreign_key = "exam_id" if shared else "archive_id"
    with db.connect() as conn:
        rows = conn.execute(f"""
            SELECT revision, updated_at, data FROM eye_archive_revisions
            WHERE {foreign_key} = ? ORDER BY revision DESC
        """, (record_id,)).fetchall()
    return [Revision(revision=row["revision"], updated_at=_utc(row["updated_at"]),
                     data=RecordData.model_validate_json(row["data"])) for row in rows]


def update_record(owner_id: str, member_id: str, before: Record, data: RecordData, *, shared: bool) -> Record | None:
    now = db.now()
    if shared:
        exam = update_exam(member_id, before.id, before.revision, growth_fields(data), now, archive_data=data)
        return _shared_record(exam, _get_annotations(exam.id)) if exam else None
    with db.connect() as conn:
        result = conn.execute("""
            UPDATE eye_archive_records SET data = ?, updated_at = ?, revision = revision + 1
            WHERE owner_id = ? AND child_id IS ? AND id = ? AND revision = ?
        """, (data.model_dump_json(), now, owner_id, None if member_id == "self" else member_id, before.id, before.revision))
        if result.rowcount != 1:
            return None
        append_revision(before, shared=False)
    return Record(id=before.id, revision=before.revision + 1, created_at=before.created_at,
                  updated_at=_utc(now), data=data)


def delete_record(owner_id: str, member_id: str, record_id: str, *, shared: bool) -> None:
    if shared:
        delete_exam(member_id, record_id)
        return
    with db.connect() as conn:
        conn.execute("DELETE FROM eye_archive_records WHERE owner_id = ? AND child_id IS ? AND id = ?",
                     (owner_id, None if member_id == "self" else member_id, record_id))
    _mark_requests_deleted(owner_id, member_id, record_id)


def request_result(owner_id: str, member_id: str, request_id: str, *, channel: str = "archive") -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute("""
            SELECT record_id, fingerprint, deleted FROM eye_archive_requests
            WHERE owner_id = ? AND member_id = ? AND channel = ? AND request_id = ?
        """, (owner_id, member_id, channel, request_id)).fetchone()


def record_request(owner_id: str, member_id: str, request_id: str, record_id: str, fingerprint: str) -> None:
    with db.connect() as conn:
        conn.execute("""
            INSERT INTO eye_archive_requests (owner_id, member_id, child_id, channel, request_id, record_id, fingerprint)
            VALUES (?, ?, ?, 'archive', ?, ?, ?)
        """, (owner_id, member_id, None if member_id == "self" else member_id, request_id, record_id, fingerprint))


def _mark_requests_deleted(owner_id: str, member_id: str, record_id: str) -> None:
    with db.connect() as conn:
        conn.execute("""
            UPDATE eye_archive_requests SET deleted = 1, fingerprint = NULL, record_id = NULL
            WHERE owner_id = ? AND member_id = ? AND record_id = ?
        """, (owner_id, member_id, record_id))


def remember_growth_deletion(child_id: str, record_id: str, owner_id: str, request_id: str) -> None:
    _mark_requests_deleted(owner_id, child_id, record_id)
    with db.connect() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO eye_archive_requests (owner_id, member_id, child_id, channel, request_id, deleted)
            VALUES (?, ?, ?, 'growth', ?, 1)
        """, (owner_id, child_id, child_id, request_id))
