"""文件与附件契约：只做文字抽取与逐项确认，不含诊断/分级/行动卡字段。"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Status = Literal["processing", "needs_confirmation", "ready", "failed"]
IssueCode = Literal["low_quality", "no_text", "extraction_failed"]
Result = Literal["view", "print", "official_link_open"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UploadResult(BaseModel):
    attachment_id: str
    session_id: str
    status: Literal["processing"]
    file_name: str
    size_bytes: int
    page_count: int
    extracted_at: str | None
    retention_until: str
    notice: str


class PageResult(BaseModel):
    page: int
    original_text: str
    recognized_text: str | None
    needs_review: bool
    issue_code: IssueCode | None


class Issue(BaseModel):
    code: IssueCode
    page: int | None


class AttachmentResult(BaseModel):
    attachment_id: str
    session_id: str
    status: Status
    attempt: int
    pages: list[PageResult]
    issues: list[Issue]
    extracted_at: str | None
    retention_until: str
    notice: str


class RetryRequest(Input):
    mode: Literal["reextract", "ocr"] = "reextract"


class RetryResult(BaseModel):
    attachment_id: str
    status: Literal["processing"]
    attempt: int
    original_preserved: bool
    started_at: str
    notice: str


class ConfirmLine(Input):
    page: Annotated[int, Field(ge=1)]
    line: Annotated[int, Field(ge=1)]
    confirmed_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ConfirmRequest(Input):
    lines: Annotated[list[ConfirmLine], Field(min_length=1, max_length=50)]
    client_token: Annotated[str, StringConstraints(min_length=16, max_length=64)] | None = None


class ConfirmedLine(BaseModel):
    page: int
    line: int
    original_text: str
    confirmed_text: str
    confirmed_at: str


class ConfirmResult(BaseModel):
    attachment_id: str
    status: Literal["ready"]
    confirmed_lines: list[ConfirmedLine]
    usage_note: str
    notice: str
