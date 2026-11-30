import json
import sqlite3
from datetime import UTC, datetime

from core import db

from ..growth_book import repository as growth_repository
from ..growth_book.schemas import Exam, ExamFields
from .schemas import (
    ORDERED_EYES, ORDERED_METRICS, DateStatus, Measurement, Member, Record, RecordData, RecordSource,
    Revision, TimelineItem,
)

SHARED_PROJECTS = frozenset({"acuity", "refraction", "axial_length"})


def init_schema(conn: sqlite3.Connection) -> None:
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
                found[row["id"]] = (_shared_record(growth_repository.exam_from_row(row), json.loads(row["annotations"] or "{}")), True)
    return found


def add_record(owner_id: str, member_id: str, data: RecordData) -> Record:
    if member_id != "self" and data.project in SHARED_PROJECTS:
        exam = growth_repository.add_exam(member_id, db.new_id(), growth_fields(data))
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
        current = growth_repository.get_exam(member_id, before.id)
        if current is None or current.revision != before.revision:
            return None
        exam = update_shared_exam(member_id, current, growth_fields(data), now, archive_data=data)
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
        delete_shared_exam(member_id, record_id)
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


def update_shared_exam(
    child_id: str, before: Exam, form: ExamFields, updated_at: float, *, archive_data: RecordData | None = None,
) -> Exam | None:
    """在调用方的事务内更新成长册记录和档案修订。"""
    after = growth_repository.update_exam(child_id, before.id, before.revision, form, updated_at)
    if after is not None:
        remember_shared_revision(before, after, archive_data)
    return after


def delete_shared_exam(child_id: str, exam_id: str) -> bool:
    """在调用方的事务内删除共享记录并保留原请求的删除标记。"""
    row = growth_repository.delete_exam(child_id, exam_id)
    if row is None:
        return False
    remember_growth_deletion(child_id, exam_id, row["owner_id"], row["request_id"])
    return True
