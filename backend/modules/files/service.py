"""附件校验、存储、确认与授权后的聊天读取。"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import PureWindowsPath
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from core import db
from core.exceptions import ApplicationError

from . import repository
from .models import Identity
from .schemas import (
    AttachmentResult, ConfirmRequest, ConfirmResult, ConfirmedLine,
    Issue, PageResult, RetryResult, UploadResult,
)

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_PHOTO_PIXELS = 24_000_000
MAX_TOTAL_CONFIRMED = 4000
NOTICE = "机器识别，需人工核对；系统不自动诊断、不自动填写检查值、不改变分级。"
CONFIRM_NOTICE = "机器识别，需人工核对。"
USAGE_NOTE = "确认文字只整理为可复制内容，不自动诊断、不自动填写检查值、不改变分级。"
RETRY_NOTICE = "已按原文件重新识别；上一轮原文与问题记录已保留。"
RECOGNIZER_STATUS = "pending_review"  # 占位识别器的状态；库中映射为 needs_confirmation
_ZONE = timezone(timedelta(hours=8))

# 原样回传附件时使用的媒体类型；前端据此决定当图片显示还是当文件下载。
CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
}


def guest_hash(patient_key: str) -> str:
    return hashlib.sha256(patient_key.encode("utf-8")).hexdigest()


def iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, _ZONE).isoformat(timespec="seconds")


def placeholder_recognize(data: bytes, page_count: int) -> dict[str, Any]:
    """占位识别器（纯函数）：不解析文件内容、不做真 OCR。

    返回每页一条空行与 pending_review 状态；OCR 供应商待接入。
    """
    pages = [
        {
            "page": page,
            "lines": [{"line": 1, "text": ""}],
            "recognized_text": None,
            "needs_review": True,
            "issue_code": "no_text",
        }
        for page in range(1, page_count + 1)
    ]
    issues = [{"code": "no_text", "page": page} for page in range(1, page_count + 1)]
    return {"status": RECOGNIZER_STATUS, "pages": pages, "issues": issues}


def validate_file(data: bytes, file_name: str) -> int:
    if len(data) > MAX_BYTES:
        raise ApplicationError(413, "文件超过 10 MiB")
    if data.startswith(b"%PDF-"):
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ApplicationError(422, "加密文件无法读取")
            pages = len(reader.pages)
        except ApplicationError:
            raise
        except Exception:
            raise ApplicationError(422, "文件损坏或不可读") from None
        if pages > MAX_PAGES:
            raise ApplicationError(413, "PDF 超过 30 页")
        if pages < 1:
            raise ApplicationError(422, "文件损坏或不可读")
        return pages
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
        from PIL import Image

        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.width * image.height > MAX_PHOTO_PIXELS:
                    raise ApplicationError(413, "图片超过 2400 万像素")
                image.verify()
        except ApplicationError:
            raise
        except Image.DecompressionBombError:
            raise ApplicationError(413, "图片超过 2400 万像素") from None
        except Exception:
            raise ApplicationError(422, "文件损坏或不可读") from None
        return 1
    raise ApplicationError(415, "仅支持 PDF、JPEG 或 PNG 文件")


def _authorize_session(identity: Identity, session_id: str) -> Any:
    row = repository.get_session(session_id)
    if row is None:
        raise ApplicationError(404, "附件不存在")
    if identity.user_id is not None:
        if row["user_id"] != identity.user_id or row["guest_key_hash"] is not None:
            raise ApplicationError(404, "附件不存在")
    elif row["user_id"] is not None or not identity.guest_hash:
        raise ApplicationError(404, "附件不存在")
    elif not hmac.compare_digest(row["guest_key_hash"] or "", identity.guest_hash):
        raise ApplicationError(404, "附件不存在")
    if row["status"] == "archived":
        raise ApplicationError(409, "会话已归档，不能新增附件")
    return row


def authorize_attachment(identity: Identity, attachment_id: str) -> Any:
    row = repository.get_attachment(attachment_id)
    if row is None:
        raise ApplicationError(404, "附件不存在")
    if identity.user_id is not None:
        if row["owner_user_id"] != identity.user_id:
            raise ApplicationError(404, "附件不存在")
    elif row["owner_user_id"] is not None or not identity.guest_hash:
        raise ApplicationError(404, "附件不存在")
    elif not hmac.compare_digest(row["guest_key_hash"] or "", identity.guest_hash):
        raise ApplicationError(404, "附件不存在")
    return row


def chat_attachment(user_id: str, session_id: str, attachment_id: str) -> Any:
    row = authorize_attachment(Identity(user_id=user_id, guest_hash=None), attachment_id)
    if row["session_id"] != session_id:
        raise ApplicationError(404, "附件不存在")
    return row


def content(identity: Identity, attachment_id: str) -> tuple[bytes, str]:
    """附件原始字节与媒体类型。只回给附件所属账号，越权一律 404。"""
    row = authorize_attachment(identity, attachment_id)
    suffix = PureWindowsPath(row["file_name"]).suffix.lower()
    return row["file_blob"], CONTENT_TYPES.get(suffix, "application/octet-stream")


def photo_for_chat(user_id: str, session_id: str, attachment_id: str) -> tuple[str, str, bytes]:
    from PIL import Image, UnidentifiedImageError

    row = chat_attachment(user_id, session_id, attachment_id)
    data = row["file_blob"]
    if len(data) > MAX_BYTES:
        raise ApplicationError(413, "文件超过 10 MiB")
    mime = photo_mime(data)
    if mime is None:
        raise ApplicationError(415, "图片识别支持 JPEG 和 PNG 附件")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_PHOTO_PIXELS:
                raise ApplicationError(413, "图片超过 2400 万像素")
            if getattr(image, "n_frames", 1) != 1:
                raise ApplicationError(415, "请选择单帧图片")
            image.load()
    except Image.DecompressionBombError:
        raise ApplicationError(413, "图片超过 2400 万像素") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise ApplicationError(422, "图片损坏或不可读") from None
    return row["file_name"], mime, data


def photo_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def record_fundus_review(user_id: str, session_id: str, attachment_id: str, data: bytes,
                         image_type: str, quality: str | None, eligible: bool | None,
                         started_at: float, *, vision_model: str | None = None) -> None:
    try:
        row = chat_attachment(user_id, session_id, attachment_id)
    except ApplicationError as error:
        if error.status_code == 404:
            return
        raise
    if row["file_blob"] == data:
        repository.save_fundus_review(
            attachment_id, hashlib.sha256(data).hexdigest(), image_type, quality, eligible, started_at,
            vision_model=vision_model,
        )


def fundus_research_photo(
    user_id: str, session_id: str, attachment_id: str, *, reviewed_at: float | None = None,
    vision_model: str | None = None,
) -> bytes | None:
    with db.transaction(write=False):
        approved = approved_fundus_photo(
            user_id, session_id, attachment_id, reviewed_at=reviewed_at, vision_model=vision_model,
        )
    return approved[1] if approved else None


def approved_fundus_photo(
    user_id: str, session_id: str, attachment_id: str, *, reviewed_at: float | None = None,
    vision_model: str | None = None,
) -> tuple[Any, bytes] | None:
    """Read the original and its approval within the caller's transaction."""
    row = chat_attachment(user_id, session_id, attachment_id)
    review = repository.get_fundus_review(attachment_id)
    if row["retention_until"] <= datetime.now(_ZONE).date().isoformat():
        raise ApplicationError(404, "附件不存在")
    data = row["file_blob"]
    if (review is not None and review["image_type"] == "fundus"
            and review["quality"] in {"good", "usable"} and review["eligible"] == 1
            and (reviewed_at is None or review["started_at"] == reviewed_at)
            and (vision_model is None or not review["vision_model"] or review["vision_model"] == vision_model)
            and review["image_sha256"] == hashlib.sha256(data).hexdigest()):
        return review, data
    return None


def read_for_chat(user_id: str, session_id: str, attachment_id: str) -> tuple[str, str]:
    """提取会话文档的文字。

    返回整份文字，不再在这里截断：截多少由工具层按 token 预算决定，并显式告诉
    模型"还有后半份、可以用 offset 续读"。
    """
    row = chat_attachment(user_id, session_id, attachment_id)
    name = row["file_name"]
    data = row["file_blob"]
    suffix = PureWindowsPath(name).suffix.lower()
    try:
        if suffix == ".pdf":
            document = PdfReader(io.BytesIO(data))
            text = "\n".join(page.extract_text() or "" for page in document.pages[:MAX_PAGES])
        elif suffix == ".docx":
            with ZipFile(io.BytesIO(data)) as document, document.open("word/document.xml") as xml:
                raw = xml.read(2 * MAX_BYTES + 1)
                if len(raw) > 2 * MAX_BYTES:
                    return name, ""
            root = ElementTree.fromstring(raw)
            text = "\n".join("".join(p.itertext()) for p in root.iter(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p",
            ))
        elif suffix in {".txt", ".md", ".csv"}:
            text = data.decode("utf-8-sig")
        else:
            raise ApplicationError(415, "请选择可提取文字的文档")
    except (PyPdfError, ElementTree.ParseError, BadZipFile, OSError, UnicodeError, ValueError, KeyError):
        return name, ""
    return name, text.strip()


def _retention(is_account: bool, now: float) -> str:
    days = 365 if is_account else 30
    return (datetime.fromtimestamp(now, _ZONE).date() + timedelta(days=days)).isoformat()


def upload(
    identity: Identity, session_id: str, file_name: str, data: bytes,
) -> UploadResult:
    _authorize_session(identity, session_id)
    page_count = validate_file(data, file_name)
    with db.transaction():
        return store_attachment(identity, session_id, file_name, data, page_count)


def store_attachment(identity: Identity, session_id: str, file_name: str, data: bytes,
                     page_count: int) -> UploadResult:
    """在调用方已授权的事务内保存校验后的附件。"""
    now = db.now()
    result = placeholder_recognize(data, page_count)
    attachment_id = db.new_id()[:20]
    owner_user_id = identity.user_id
    guest_key_hash = None if owner_user_id else identity.guest_hash
    # 原文与识别结果分别落列；占位阶段原文本身就是空行，不伪装为已识别内容。
    original_pages = [{"page": p["page"], "lines": p["lines"]} for p in result["pages"]]
    recognized_pages = [
        {"page": p["page"], "recognized_text": p["recognized_text"],
         "needs_review": p["needs_review"], "issue_code": p["issue_code"]}
        for p in result["pages"]
    ]
    repository.insert_attachment(
        attachment_id=attachment_id, session_id=session_id,
        owner_user_id=owner_user_id, guest_key_hash=guest_key_hash,
        file_name=file_name[:120], size_bytes=len(data), page_count=page_count,
        status="needs_confirmation", attempt=1, file_blob=data,
        original_pages=original_pages, recognized_pages=recognized_pages,
        issues=result["issues"], extracted_at=now,
        retention_until=_retention(owner_user_id is not None, now), now=now,
    )
    return UploadResult(
        attachment_id=attachment_id, session_id=session_id, status="processing",
        file_name=file_name[:120], size_bytes=len(data), page_count=page_count,
        extracted_at=None, retention_until=_retention(owner_user_id is not None, now), notice=NOTICE,
    )


def get_result(identity: Identity, attachment_id: str) -> AttachmentResult:
    row = authorize_attachment(identity, attachment_id)
    original = {p["page"]: p.get("lines", []) for p in json.loads(row["original_pages"])}
    recognized = json.loads(row["recognized_pages"])
    pages = []
    for entry in recognized:
        page = entry["page"]
        text = "\n".join(line.get("text", "") for line in original.get(page, []))
        pages.append(PageResult(
            page=page, original_text=text, recognized_text=entry.get("recognized_text"),
            needs_review=entry.get("needs_review", True), issue_code=entry.get("issue_code"),
        ))
    return AttachmentResult(
        attachment_id=attachment_id, session_id=row["session_id"], status=row["status"],
        attempt=row["attempt"], pages=pages, issues=[Issue(**i) for i in json.loads(row["issues"])],
        extracted_at=iso(row["extracted_at"]), retention_until=row["retention_until"], notice=CONFIRM_NOTICE,
    )


def retry(identity: Identity, attachment_id: str, mode: str) -> RetryResult:
    row = authorize_attachment(identity, attachment_id)
    if row["status"] in {"processing", "ready"}:
        raise ApplicationError(409, "附件正在处理中或已完成确认")
    now = db.now()
    attempt = row["attempt"] + 1
    result = placeholder_recognize(b"", row["page_count"])
    recognized_pages = [
        {"page": p["page"], "recognized_text": p["recognized_text"],
         "needs_review": p["needs_review"], "issue_code": p["issue_code"]}
        for p in result["pages"]
    ]
    with db.transaction():
        repository.update_extraction(
            attachment_id, "needs_confirmation", attempt, recognized_pages, result["issues"], now, now,
        )
    return RetryResult(
        attachment_id=attachment_id, status="processing", attempt=attempt,
        original_preserved=True, started_at=iso(now), notice=RETRY_NOTICE,
    )


def _confirm_result(attachment_id: str, rows: list[Any]) -> ConfirmResult:
    return ConfirmResult(
        attachment_id=attachment_id, status="ready",
        confirmed_lines=[ConfirmedLine(
            page=row["page"], line=row["line"], original_text=row["original_text"],
            confirmed_text=row["confirmed_text"], confirmed_at=iso(row["confirmed_at"]),
        ) for row in rows],
        usage_note=USAGE_NOTE, notice=CONFIRM_NOTICE,
    )


def confirm(identity: Identity, attachment_id: str, form: ConfirmRequest) -> ConfirmResult:
    row = authorize_attachment(identity, attachment_id)
    if row["status"] not in {"needs_confirmation", "ready"}:
        raise ApplicationError(409, "附件尚未完成识别")
    requested = [(line.page, line.line, line.confirmed_text) for line in form.lines]
    if sum(len(text) for _, _, text in requested) > MAX_TOTAL_CONFIRMED:
        raise ApplicationError(422, "确认文字合并后超过 4000 字符")
    original = {
        (p["page"], line["line"]): line.get("text", "")
        for p in json.loads(row["original_pages"]) for line in p.get("lines", [])
    }
    if len({(page, line) for page, line, _ in requested}) != len(requested):
        raise ApplicationError(422, "行号重复")
    if any((page, line) not in original for page, line, _ in requested):
        raise ApplicationError(422, "行号不存在")

    if form.client_token:
        previous = repository.get_confirmation_by_token(attachment_id, form.client_token)
        if previous:
            old = {(r["page"], r["line"], r["confirmed_text"]) for r in previous}
            if old != set(requested):
                raise ApplicationError(409, "同键异内容重试")
            return _confirm_result(attachment_id, previous)

    now = db.now()
    with db.transaction():
        repository.save_confirmations(
            attachment_id,
            [(page, line, original[(page, line)], text, now) for page, line, text in requested],
            form.client_token,
        )
        repository.set_status(attachment_id, "ready", now)
    saved = [
        {"page": p, "line": l, "original_text": original[(p, l)], "confirmed_text": t, "confirmed_at": iso(now)}
        for p, l, t in requested
    ]
    return ConfirmResult(
        attachment_id=attachment_id, status="ready",
        confirmed_lines=[ConfirmedLine(**item) for item in saved],
        usage_note=USAGE_NOTE, notice=CONFIRM_NOTICE,
    )


def model_input_lines(identity: Identity, attachment_id: str) -> list[Any]:
    """下游模型/规则只能从这里取文字：未确认的行永远不在结果里。"""
    authorize_attachment(identity, attachment_id)
    return repository.confirmed_lines(attachment_id)


def delete(identity: Identity, attachment_id: str) -> None:
    authorize_attachment(identity, attachment_id)
    with db.transaction():
        repository.delete_attachment(attachment_id)


def purge_expired() -> int:
    return repository.purge_expired(date.today().isoformat())
