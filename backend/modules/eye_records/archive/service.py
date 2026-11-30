import base64
import hashlib
import hmac
import json
from datetime import UTC, date, datetime

from core import config, db
from core.exceptions import ApplicationError

from ..growth_book import repository as growth_repository
from ..growth_book.schemas import Child
from . import repository
from .comparison import compare
from .schemas import (
    ORDERED_EYES, ORDERED_METRICS, Availability, Comparison, CorrectRecord, CreateRecord, DateStatus,
    EnableSelf, Member, Members, PrintData, Record, RecordData, RecordDetail, RecordResult, Timeline,
    source_lines,
)

ARCHIVE_CONSENT_VERSION = "eye-health-archive-1"
MISSING = "档案或记录不存在"
CLOSED = "档案资料收集暂未开放"
CONSENT_CHANGED = "同意说明已更新，请重新确认"
REQUEST_CONFLICT = "请求标识已用于其他内容"
REVISION_CONFLICT = "这条记录已被更新，请查看最新内容"


def archive_availability() -> Availability:
    enabled = config.EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED
    return Availability(collection_enabled=enabled, child_collection_enabled=enabled and config.EYE_RECORDS_COLLECTION_ENABLED,
                        consent_version=ARCHIVE_CONSENT_VERSION)


def _from_child(child: Child) -> Member:
    return Member(id=child.id, kind="child", nickname=child.nickname, consent_version=child.consent_version,
                  consent_at=datetime.fromtimestamp(child.consent_at, UTC) if child.consent_at is not None else None)


def members(owner_id: str) -> Members:
    with db.transaction(write=False):
        return Members(items=[repository.self_member(owner_id), *map(_from_child, growth_repository.list_children(owner_id))])


def enable_self(owner_id: str, form: EnableSelf) -> Member:
    if not config.EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED:
        raise ApplicationError(503, CLOSED)
    if form.consent_version != ARCHIVE_CONSENT_VERSION:
        raise ApplicationError(409, CONSENT_CHANGED)
    with db.transaction():
        return repository.enable_self(owner_id, form.nickname, ARCHIVE_CONSENT_VERSION)


def owned_member(owner_id: str, member_id: str) -> Member:
    if member_id == "self":
        member = repository.self_member(owner_id)
        if member.consent_at is not None:
            return member
    elif child := growth_repository.get_child(owner_id, member_id):
        return _from_child(child)
    raise ApplicationError(404, MISSING)


def _selected(owner_id: str, member_id: str, record_ids: list[str]) -> dict[str, tuple[Record, bool]]:
    found = repository.records(owner_id, member_id, record_ids)
    if len(found) != len(set(record_ids)):
        raise ApplicationError(404, MISSING)
    return found


def owned_record(owner_id: str, member_id: str, record_id: str) -> tuple[Record, bool]:
    return _selected(owner_id, member_id, [record_id])[record_id]


def _check_writable(member: Member) -> None:
    flags = archive_availability()
    if not (flags.collection_enabled if member.kind == "self" else flags.child_collection_enabled):
        raise ApplicationError(503, CLOSED)
    if member.kind == "self" and member.consent_version != flags.consent_version:
        raise ApplicationError(409, CONSENT_CHANGED)


def _cursor_signature(owner_id: str, member_id: str, status: DateStatus, payload: bytes) -> bytes:
    scope = f"{owner_id}:{member_id}:{status}:".encode()
    return hmac.digest(repository.cursor_key(), scope + payload, "sha256")


def _encode_cursor(owner_id: str, member_id: str, status: DateStatus, record_id: str) -> str:
    payload = record_id.encode()
    signature = _cursor_signature(owner_id, member_id, status, payload)
    return base64.urlsafe_b64encode(signature + payload).decode().rstrip("=")


def _decode_cursor(owner_id: str, member_id: str, status: DateStatus, cursor: str) -> tuple[str, float, str]:
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        signature, payload = raw[:32], raw[32:]
        if len(raw) != 64 or not hmac.compare_digest(signature, _cursor_signature(owner_id, member_id, status, payload)):
            raise ValueError
        position = repository.timeline_position(owner_id, member_id, status, payload.decode("ascii"))
        if position is None:
            raise ValueError
    except (ValueError, TypeError):
        raise ApplicationError(422, "分页游标无效，请重新加载时间线") from None
    return position


def timeline(owner_id: str, member_id: str, status: DateStatus, limit: int, cursor: str | None) -> Timeline:
    with db.transaction(write=False):
        owned_member(owner_id, member_id)
        before = _decode_cursor(owner_id, member_id, status, cursor) if cursor is not None else None
        rows = repository.timeline(owner_id, member_id, status, limit + 1, before)
        next_cursor = _encode_cursor(owner_id, member_id, status, rows[limit - 1].id) if len(rows) > limit else None
    return Timeline(items=rows[:limit], next_cursor=next_cursor)


def _fingerprint(form: CreateRecord | CorrectRecord, data: RecordData, record_id: str | None) -> str:
    value = {
        "method": "PATCH" if isinstance(form, CorrectRecord) else "POST",
        "record_id": record_id,
        "expected_revision": getattr(form, "expected_revision", None),
        "data": data.model_dump(mode="json"),
    }
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _normalize_data(form: CreateRecord | CorrectRecord) -> RecordData:
    data = RecordData.model_validate(form.data.model_dump())
    data.measurements.sort(key=lambda item: (ORDERED_EYES.index(item.eye), ORDERED_METRICS.index(item.metric)))
    return data


def _validate_data(data: RecordData) -> None:
    if data.exam_time and data.exam_date is None:
        raise ApplicationError(422, "填写检查时间前须核对检查日期")
    if (data.project == "other") != (data.project_label is not None):
        raise ApplicationError(422, "其他项目须填写原件项目名称")
    if (data.correction and data.project != "acuity") or (data.cycloplegia and data.project != "refraction"):
        raise ApplicationError(422, "测量条件与检查项目不匹配")
    if data.measurements and (data.review == "laterality_conflict" or data.project == "other"):
        raise ApplicationError(422, "眼别冲突或其他项目仅保留原文")
    keys = set()
    lines = source_lines(data.source.text)
    metrics = ("sphere", "cylinder", "axis") if data.project == "refraction" else ("value",)
    for item in data.measurements:
        key = (item.eye, item.metric)
        if key in keys or item.metric not in metrics:
            raise ApplicationError(422, "请按检查项目逐眼填写，每个指标只录入一次")
        keys.add(key)
        if item.source_line is None:
            if data.review == "confirmed":
                raise ApplicationError(422, "已核对的数值须关联原文行")
        elif item.source_line > len(lines) or not lines[item.source_line - 1].strip():
            raise ApplicationError(422, "数值引用的原文行不存在或为空")


def _replay(owner_id: str, member_id: str, request_id: str, fingerprint: str) -> Record | None:
    saved = repository.request_result(owner_id, member_id, request_id)
    if saved is None:
        return None
    if saved["deleted"]:
        raise ApplicationError(404, MISSING)
    if saved["fingerprint"] != fingerprint:
        raise ApplicationError(409, REQUEST_CONFLICT)
    return owned_record(owner_id, member_id, saved["record_id"])[0]


def create_record(owner_id: str, member_id: str, form: CreateRecord) -> RecordResult:
    with db.transaction():
        member = owned_member(owner_id, member_id)
        _check_writable(member)
        data = _normalize_data(form)
        fingerprint = _fingerprint(form, data, None)
        if record := _replay(owner_id, member_id, form.request_id, fingerprint):
            return RecordResult(record=record)
        _validate_data(data)
        record = repository.add_record(owner_id, member_id, data)
        repository.record_request(owner_id, member_id, form.request_id, record.id, fingerprint)
    return RecordResult(record=record)


def detail(owner_id: str, member_id: str, record_id: str) -> RecordDetail:
    with db.transaction(write=False):
        owned_member(owner_id, member_id)
        record, shared = owned_record(owner_id, member_id, record_id)
        return RecordDetail(record=record, history=repository.history(record_id, shared=shared))


def correct_record(owner_id: str, member_id: str, record_id: str, form: CorrectRecord) -> RecordResult:
    with db.transaction():
        member = owned_member(owner_id, member_id)
        before, shared = owned_record(owner_id, member_id, record_id)
        _check_writable(member)
        data = _normalize_data(form)
        fingerprint = _fingerprint(form, data, record_id)
        if record := _replay(owner_id, member_id, form.request_id, fingerprint):
            return RecordResult(record=record)
        if before.revision != form.expected_revision:
            raise ApplicationError(409, REVISION_CONFLICT)
        if before.data.project != data.project:
            raise ApplicationError(422, "记录的检查项目不能修改")
        _validate_data(data)
        record = before if before.data == data else repository.update_record(owner_id, member_id, before, data, shared=shared)
        if record is None:
            raise ApplicationError(409, REVISION_CONFLICT)
        repository.record_request(owner_id, member_id, form.request_id, record.id, fingerprint)
    return RecordResult(record=record)


def delete_record(owner_id: str, member_id: str, record_id: str) -> None:
    with db.transaction():
        owned_member(owner_id, member_id)
        _, shared = owned_record(owner_id, member_id, record_id)
        repository.delete_record(owner_id, member_id, record_id, shared=shared)


def compare_records(owner_id: str, member_id: str, record_ids: list[str]) -> Comparison:
    with db.transaction(write=False):
        owned_member(owner_id, member_id)
        found = _selected(owner_id, member_id, record_ids)
        if len(found) != 2:
            raise ApplicationError(422, "请选择两条不同的检查记录")
        records = [found[record_id][0] for record_id in record_ids]
    return compare(records)


def archive_print_data(owner_id: str, member_id: str, record_ids: list[str]) -> PrintData:
    with db.transaction(write=False):
        member = owned_member(owner_id, member_id)
        found = _selected(owner_id, member_id, record_ids)
        if len(found) != len(record_ids):
            raise ApplicationError(422, "请选择 1 到 100 条不同的检查记录")
        records = [record for record, _ in found.values()]
    records.sort(key=lambda record: (record.data.exam_date or date.min, record.created_at, record.id), reverse=True)
    return PrintData(member=member, records=records)
