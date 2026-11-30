"""历史会话的 HTTP 绑定：列表、搜索、标签、收藏、置顶、归档、改名、删除、导出。

路径仍在 `/api/patient/*` 下（URL 是已发布契约，不随模块归属变化）。单会话内的
对话与分级接口在 `modules/chat/router.py`。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Query, Response

from common import deps as auth
from modules.conversation.schemas import (
    ArchiveSessionRequest, PinSessionRequest,
    RenameSessionRequest,
)
from modules.conversation import service

router = APIRouter()

PatientKey = Annotated[str | None, Header(alias="X-Patient-Key")]


@router.get("/patient/sessions")
async def history(user: auth.OptionalUser, patient_key: PatientKey = None,
                  archived: bool = False) -> dict[str, Any]:
    """问询历史。archived=false（默认）是置顶在前的在架列表，true 是已归档列表。"""
    return await service.history(user, patient_key, archived)


@router.post("/patient/sessions/search")
async def search(body: dict[str, Any], user: auth.OptionalUser,
                 patient_key: PatientKey = None) -> dict[str, Any]:
    """标题/正文/日期/状态/标签检索；集合端点缺凭据返回 401。"""
    return await service.search(body, user, patient_key)


@router.get("/patient/sessions/{session_id}")
async def detail(
    session_id: str, user: auth.OptionalUser, patient_key: PatientKey = None,
) -> dict[str, Any]:
    return await service.detail(session_id, user, patient_key)


@router.patch("/patient/sessions/{session_id}")
async def rename(
    session_id: str, body: RenameSessionRequest, user: auth.OptionalUser,
    patient_key: PatientKey = None,
) -> dict[str, str]:
    """修改问询显示标题，保留活动时间与已有记录。"""
    return await service.rename(session_id, body.title, user, patient_key)


@router.delete("/patient/sessions/{session_id}")
async def remove(
    session_id: str, user: auth.OptionalUser, patient_key: PatientKey = None,
) -> dict[str, Any]:
    """删除这次问询及其资料与提醒。"""
    return await service.remove(session_id, user, patient_key)


@router.patch("/patient/sessions/{session_id}/pin")
async def pin(session_id: str, body: PinSessionRequest, user: auth.OptionalUser,
              patient_key: PatientKey = None) -> dict[str, Any]:
    """置顶或取消置顶一次问询；已归档的会话必须先恢复。"""
    return await service.set_pin(session_id, body.pinned, user, patient_key)


@router.patch("/patient/sessions/{session_id}/archive")
async def archive(session_id: str, body: ArchiveSessionRequest, user: auth.OptionalUser,
                  patient_key: PatientKey = None) -> dict[str, Any]:
    """归档或恢复一次问询；恢复后回到原来的更新时间位置。"""
    return await service.set_archive(session_id, body.archived, user, patient_key)


@router.put("/patient/sessions/{session_id}/tags")
async def tags(session_id: str, body: dict[str, Any], user: auth.OptionalUser,
               patient_key: PatientKey = None) -> dict[str, Any]:
    """整组替换标签；归档会话只读。"""
    return await service.set_tags(session_id, body, user, patient_key)


@router.get("/patient/sessions/{session_id}/messages")
async def messages(session_id: str, user: auth.OptionalUser, patient_key: PatientKey = None,
                   limit: Annotated[int | None, Query(ge=1, le=100)] = None,
                   cursor: str | None = None) -> dict[str, Any]:
    """无分页参数时保留全量响应；传 limit 或 cursor 后向更早的消息翻页。"""
    return await service.message_list(session_id, user, patient_key, limit, cursor)


@router.get("/patient/sessions/{session_id}/bookmarks")
async def bookmarks(session_id: str, user: auth.OptionalUser, patient_key: PatientKey = None,
                    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
                    cursor: str | None = None) -> dict[str, Any]:
    return await service.bookmarks(session_id, user, patient_key, limit, cursor)


@router.put("/patient/sessions/{session_id}/messages/{message_id}/bookmark")
async def bookmark(session_id: str, message_id: str, body: dict[str, Any],
                   user: auth.OptionalUser, patient_key: PatientKey = None) -> dict[str, Any]:
    return await service.set_bookmark(session_id, message_id, body, user, patient_key)


@router.put("/patient/sessions/{session_id}/messages/{message_id}/feedback")
async def feedback(session_id: str, message_id: str, body: dict[str, Any],
                   user: auth.OptionalUser, patient_key: PatientKey = None) -> dict[str, Any]:
    return await service.set_feedback(session_id, message_id, body, user, patient_key)


@router.get("/patient/export")
async def export(user: auth.CurrentUser) -> dict[str, Any]:
    """导出当前账号的全部患者记录。"""
    return await service.export_all(user)


@router.get("/patient/sessions/{session_id}/export")
async def export_session(session_id: str, user: auth.OptionalUser,
                         patient_key: PatientKey = None) -> dict[str, Any]:
    """导出单个问询会话的全部记录；与全量导出并存，对象级越权一律 404。"""
    return await service.export_one(session_id, user, patient_key)
