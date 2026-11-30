"""对话接口的 HTTP 绑定：只做参数绑定与依赖注入，业务在 service.py。

历史会话的管理面（列表、搜索、标签、收藏、置顶、归档、改名、删除、导出）
在 `modules/conversation/router.py`，路径仍挂在 `/api/patient/*` 下。

匿名会话用请求头 `X-Patient-Key` 认领（由客户端生成并保存）；登录会话按账号认领。
急症指引与急症问询都不要求登录。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Response, UploadFile
from fastapi.responses import StreamingResponse

from common import deps as auth
from modules.chat import service, streaming
from modules.chat.services import attachments
from modules.chat.schemas import (
    ContinueRequest, IntakeRequest, MaterialRequest, MessageRequest, ReminderRequest,
    SessionRequest,
)

router = APIRouter()

PatientKey = Annotated[str | None, Header(alias="X-Patient-Key")]
Accept = Annotated[str, Header()]


@router.post("/patient/sessions", status_code=201)
async def create_session(body: SessionRequest, user: auth.OptionalUser) -> dict[str, Any]:
    return await service.create_dialogue(body, user)


@router.post("/patient/sessions/{session_id}/attachments", status_code=201)
def upload_attachments(session_id: str, files: list[UploadFile], user: auth.OptionalUser,
                       patient_key: PatientKey = None) -> dict[str, Any]:
    return attachments.upload(session_id, files, user, patient_key)


@router.post("/patient/sessions/{session_id}/messages", response_model=None)
async def message(session_id: str, body: MessageRequest, user: auth.OptionalUser,
                  patient_key: PatientKey = None, accept: Accept = "") -> dict[str, Any] | StreamingResponse:
    if streaming.MEDIA_TYPE in accept:
        await service.check_message_access(session_id, body, user, patient_key)
        return StreamingResponse(
            streaming.message_events(lambda progress: service.submit_message(
                session_id, body, user, patient_key, on_progress=progress,
            )),
            media_type=streaming.MEDIA_TYPE, headers=streaming.HEADERS,
        )
    return await service.submit_message(session_id, body, user, patient_key)


@router.post("/patient/sessions/{session_id}/messages/{client_message_id}/cancel")
async def cancel(
    session_id: str, client_message_id: str, user: auth.OptionalUser,
    patient_key: PatientKey = None,
) -> dict[str, Any]:
    """停止回复（逻辑取消）：只落取消标志，不杀在途模型调用。"""
    return await service.cancel_turn(session_id, client_message_id, user, patient_key)


@router.get("/patient/safety")
async def safety() -> dict[str, Any]:
    """首屏急症清单与就医指引。不依赖登录、模型与检索。"""
    return service.safety_guide()


@router.get("/patient/rules")
async def rules() -> dict[str, Any]:
    """已发布规则清单（ID、版本、来源），供审核与核对。"""
    return service.rule_catalog()


@router.post("/patient/intake")
async def intake(body: IntakeRequest, user: auth.OptionalUser) -> dict[str, Any]:
    """开始一次问询；返回分级、行动卡与追问。无需登录。"""
    return await service.start(body, user)


@router.get("/patient/personal")
async def personal(response: Response, user: auth.OptionalUser,
                   patient_key: PatientKey = None) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await service.personal_records(user, patient_key)


@router.post("/patient/sessions/{session_id}/answers")
async def answer(
    session_id: str, body: ContinueRequest, user: auth.OptionalUser,
    patient_key: PatientKey = None,
) -> dict[str, Any]:
    """回答追问，重新评估并生成新一版行动卡。"""
    return await service.continue_session(session_id, body, user, patient_key)


@router.post("/patient/sessions/{session_id}/reassess")
async def reassess(
    session_id: str, body: ContinueRequest, user: auth.OptionalUser,
    patient_key: PatientKey = None,
) -> dict[str, Any]:
    """症状变化后复评：新症状会生成新的行动卡，旧卡保留。"""
    return await service.continue_session(session_id, body, user, patient_key)


@router.post("/patient/sessions/{session_id}/materials")
async def material(
    session_id: str, body: MaterialRequest, user: auth.OptionalUser,
    patient_key: PatientKey = None,
) -> dict[str, Any]:
    """粘贴检查单文字，按原文逐行核对。"""
    return await service.add_material(session_id, body, user, patient_key)


@router.post("/patient/sessions/{session_id}/reminders")
async def reminder(
    session_id: str, body: ReminderRequest, user: auth.OptionalUser,
    patient_key: PatientKey = None,
) -> dict[str, Any]:
    """记录提醒（只接受能指出来源的安排）。"""
    return await service.add_reminder(session_id, body, user, patient_key)


@router.get("/patient/sessions/{session_id}/summary", response_model=None)
@router.post("/patient/sessions/{session_id}/summary", response_model=None)
async def summary(
    session_id: str, user: auth.OptionalUser, patient_key: PatientKey = None,
    advice_message_id: str | None = None, accept: Accept = "",
) -> dict[str, Any] | StreamingResponse:
    """生成可保存、可带走的就医摘要。"""
    result = await service.summary(session_id, user, patient_key, advice_message_id)
    if streaming.MEDIA_TYPE in accept:
        return StreamingResponse(streaming.summary_events(result), media_type=streaming.MEDIA_TYPE,
                                 headers=streaming.HEADERS)
    return result
