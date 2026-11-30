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
) -> Exam | None:
    """条件更新一条记录；`WHERE revision = ?` 让「比较-写入」在同一个事务内原子完成。

    返回受影响行数为 0 时表示版本已在别处前进（并发窗口），调用方按 409 处理。
    """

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
        return exam_from_row(row)


def delete_exam(child_id: str, exam_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute("""
            DELETE FROM eye_exams WHERE child_id = ? AND id = ?
            RETURNING request_id, (SELECT owner_id FROM eye_children WHERE id = ?) AS owner_id
        """, (child_id, exam_id, child_id)).fetchone()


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
