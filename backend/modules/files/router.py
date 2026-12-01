"""文件与附件 HTTP 绑定：Bearer 与 X-Patient-Key 二选一，对象越权一律 404。"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from common import deps as auth
from core.exceptions import ApplicationError

from . import service
from .schemas import (
    AttachmentResult, ConfirmRequest, ConfirmResult, RetryRequest, RetryResult, UploadResult,
)

router = APIRouter(prefix="/files", tags=["files"])


async def resolve_identity(
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    patient_key: Annotated[str | None, Header(alias="X-Patient-Key")] = None,
) -> service.Identity:
    if authorization and patient_key:
        raise ApplicationError(422, "凭据只能选择 Bearer 或 X-Patient-Key 之一")
    if authorization:
        if not authorization.lower().startswith("bearer "):
            raise ApplicationError(401, "未登录")
        user = await auth.optional_user(authorization)
        if user is None:
            raise ApplicationError(401, "登录已过期，请重新登录")
        return service.Identity(user_id=user["id"], guest_hash=None)
    if patient_key:
        return service.Identity(user_id=None, guest_hash=service.guest_hash(patient_key))
    raise ApplicationError(401, "未登录")


IdentityDep = Annotated[service.Identity, Depends(resolve_identity)]


@router.post("/attachments", status_code=202, response_model=UploadResult)
async def upload(
    identity: IdentityDep,
    session_id: Annotated[str, Form(min_length=1, max_length=80)],
    file: Annotated[UploadFile, File()],
) -> UploadResult:
    data = await file.read()
    name = Path(file.filename or "upload").name[:120]
    return await run_in_threadpool(service.upload, identity, session_id, name, data)


@router.get("/attachments/{attachment_id}", response_model=AttachmentResult)
def get_result(attachment_id: str, identity: IdentityDep) -> AttachmentResult:
    return service.get_result(identity, attachment_id)


@router.get("/attachments/{attachment_id}/content")
def content(attachment_id: str, identity: IdentityDep) -> Response:
    """原样回传附件字节：图片用于缩略图，文档用于下载。"""
    data, media_type = service.content(identity, attachment_id)
    # 缓存策略由 main.py 的私有路径中间件统一设成 no-store。
    return Response(content=data, media_type=media_type,
                    headers={"X-Content-Type-Options": "nosniff"})


@router.post("/attachments/{attachment_id}/retry", status_code=202, response_model=RetryResult)
def retry(attachment_id: str, identity: IdentityDep, form: RetryRequest = RetryRequest()) -> RetryResult:
    return service.retry(identity, attachment_id, form.mode)


@router.post("/attachments/{attachment_id}/confirm", response_model=ConfirmResult)
def confirm(attachment_id: str, identity: IdentityDep, form: ConfirmRequest) -> ConfirmResult:
    return service.confirm(identity, attachment_id, form)


@router.delete("/attachments/{attachment_id}", status_code=204, response_class=Response)
def delete(attachment_id: str, identity: IdentityDep) -> Response:
    service.delete(identity, attachment_id)
    return Response(status_code=204)
