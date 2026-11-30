import base64
import binascii
import hashlib
import hmac
import json
import sqlite3
from datetime import UTC, datetime

from core import config, db
from core.exceptions import ApplicationError

from . import repository
from .schemas import CreateSheet, SheetContent, SheetDetails, SheetPage, SheetSummary, UpdateSheet

NOTICE_VERSIONS = {"self": "visit-prep-storage-v1", "authorized_adult": "visit-prep-storage-v1",
                   "guardian": "visit-prep-guardian-v1"}
IDEMPOTENCY_SECONDS = 24 * 60 * 60


def require_sheet(user_id: str, sheet_id: str) -> sqlite3.Row:
    row = repository.get_sheet(user_id, sheet_id)
    if row is None:
        raise ApplicationError(404, "准备单不存在")
    return row


def details(row: sqlite3.Row) -> SheetDetails:
    return SheetDetails(
        id=row["id"], revision=row["revision"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        content=SheetContent.model_validate_json(row["content"]),
    )


def _sign_cursor(user_id: str, payload: bytes) -> bytes:
    return hmac.digest(repository.cursor_key(), user_id.encode() + b":" + payload, "sha256")


def _encode_cursor(user_id: str, row: sqlite3.Row) -> str:
    payload = json.dumps([row["updated_at"], row["id"]]).encode()
    return base64.urlsafe_b64encode(_sign_cursor(user_id, payload) + payload).decode().rstrip("=")


def _decode_cursor(user_id: str, cursor: str) -> tuple[float, str]:
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise ApplicationError(422, "分页游标无效") from None
    signature, payload = raw[:32], raw[32:]
    if not hmac.compare_digest(signature, _sign_cursor(user_id, payload)):
        raise ApplicationError(422, "分页游标无效")
    timestamp, sheet_id = json.loads(payload)
    return timestamp, sheet_id


def list_sheets(user_id: str, limit: int, cursor: str | None) -> SheetPage:
    before = _decode_cursor(user_id, cursor) if cursor is not None else None
    rows = repository.list_sheets(user_id, limit + 1, before)
    items = [
        SheetSummary(
            id=row["id"], revision=row["revision"], updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
            title=row["title"], subject_label=row["subject_label"], location=row["location"],
            appointment=json.loads(row["appointment"]) if row["appointment"] is not None else None,
        )
        for row in rows[:limit]
    ]
    next_cursor = _encode_cursor(user_id, rows[limit - 1]) if len(rows) > limit else None
    return SheetPage(items=items, next_cursor=next_cursor)


def _require_collection(role: str) -> None:
    if not config.VISIT_PREP_COLLECTION_ENABLED:
        raise ApplicationError(503, "账号准备单暂时停止新增和更新。可以保存到本机或打印。")
    if role == "guardian":
        raise ApplicationError(503, "监护人代填的账号保存暂未开放。可以保存到本机或打印。")


def create_sheet(user_id: str, request_key: str, form: CreateSheet) -> tuple[SheetDetails, bool]:
    authorization = form.authorization
    normalized = json.dumps(form.model_dump(mode="json"), sort_keys=True, ensure_ascii=True)
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    with db.transaction():
        now = db.now()
        repository.expire_creations(now)
        previous = repository.get_creation(user_id, request_key)
        if previous is not None:
            if previous["sheet_id"] is None:
                raise ApplicationError(410, "这次创建的准备单已删除")
            if previous["request_digest"] != digest:
                raise ApplicationError(409, "此保存请求已用于其他内容，请核对之前的保存结果")
            return details(require_sheet(user_id, previous["sheet_id"])), False

        _require_collection(authorization.role)
        if authorization.notice_version != NOTICE_VERSIONS[authorization.role]:
            raise ApplicationError(422, "账号保存告知已更新，请刷新页面并重新确认")
        sheet_id = db.new_id()
        repository.insert_sheet(
            user_id, sheet_id, form.content.model_dump(mode="json"), authorization.role,
            authorization.notice_version, now,
        )
        repository.insert_creation(user_id, request_key, sheet_id, digest, now + IDEMPOTENCY_SECONDS)
        return details(require_sheet(user_id, sheet_id)), True


def _require_revision(row: sqlite3.Row, expected_revision: int) -> None:
    if row["revision"] != expected_revision:
        raise ApplicationError(409, "这份准备单已更新，请查看最新版本")


def update_sheet(user_id: str, sheet_id: str, form: UpdateSheet) -> SheetDetails:
    with db.transaction():
        row = require_sheet(user_id, sheet_id)
        _require_collection(row["role"])
        _require_revision(row, form.expected_revision)
        repository.update_sheet(user_id, sheet_id, form.content.model_dump(mode="json"), db.now())
        return details(require_sheet(user_id, sheet_id))


def delete_sheet(user_id: str, sheet_id: str, expected_revision: int) -> None:
    with db.transaction():
        _require_revision(require_sheet(user_id, sheet_id), expected_revision)
        repository.delete_sheet(user_id, sheet_id)
