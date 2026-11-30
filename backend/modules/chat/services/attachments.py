"""校验并原子保存一次多选的聊天附件。"""

import io
from pathlib import PureWindowsPath
from zipfile import BadZipFile, ZipFile

from fastapi import UploadFile

from core import db
from core.exceptions import ApplicationError
from modules.chat.services.access import _authorize, _ensure_writable
from modules.files import service as files
from modules.files.repository import list_session_attachments
from modules.user.models import User


def _page_count(name: str, data: bytes) -> int:
    suffix = PureWindowsPath(name).suffix.lower()
    if suffix in {".txt", ".md", ".csv"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ApplicationError(422, "文本文件需要使用 UTF-8 编码") from None
        if not text.strip() or any(ord(c) < 32 and c not in "\r\n\t" for c in text):
            raise ApplicationError(422, "无法读取文本文件")
        return 1
    if suffix == ".docx":
        try:
            with ZipFile(io.BytesIO(data)) as document:
                required = {"[Content_Types].xml", "word/document.xml"}
                if required.issubset(document.namelist()):
                    return 1
        except BadZipFile:
            pass
        raise ApplicationError(422, "无法读取 Word 文档")
    if suffix in {".pdf", ".png", ".jpg", ".jpeg"}:
        return files.validate_file(data, name)
    raise ApplicationError(415, "支持 PDF、DOCX、TXT、Markdown、CSV、JPEG 和 PNG")


def upload(session_id: str, uploads: list[UploadFile], user: User | None, key: str | None) -> dict:
    _ensure_writable(_authorize(session_id, user, key))
    if not 1 <= len(uploads) <= 10:
        raise ApplicationError(422, "每次可选择 1 至 10 个文件")
    validated = []
    total = 0
    for item in uploads:
        name = PureWindowsPath(item.filename or "").name
        data = item.file.read(files.MAX_BYTES + 1)
        total += len(data)
        if len(data) > files.MAX_BYTES or total > 25 * 1024 * 1024:
            raise ApplicationError(413, "单个文件最多 10 MiB，每次合计最多 25 MiB")
        validated.append((name, data, _page_count(name, data)))

    identity = files.Identity(user_id=user["id"] if user else None,
                              guest_hash=files.guest_hash(key) if key and not user else None)
    with db.transaction():
        _ensure_writable(_authorize(session_id, user, key))
        for name, data, pages in validated:
            files.store_attachment(identity, session_id, name, data, pages)
        return {"attachments": list_session_attachments(session_id)}
