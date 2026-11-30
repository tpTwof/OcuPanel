"""Authenticated reminder, summary, and personal record routes."""

from fastapi import APIRouter, Response
from fastapi.responses import StreamingResponse

from common.deps import CurrentUser
from modules.chat import streaming
from modules.chat.utils import service
from modules.chat.utils.schemas import ReminderRequest

router = APIRouter()


@router.get("/patient/personal")
async def personal(response: Response, user: CurrentUser):
    response.headers["Cache-Control"] = "no-store"
    return await service.personal_records(user)


@router.post("/patient/sessions/{session_id}/reminders")
async def reminder(session_id: str, body: ReminderRequest, user: CurrentUser):
    return await service.add_reminder(session_id, body, user)


@router.get("/patient/sessions/{session_id}/summary", response_model=None)
@router.post("/patient/sessions/{session_id}/summary", response_model=None)
async def summary(session_id: str, user: CurrentUser, advice_message_id: str | None = None):
    """生成摘要。与对话一样逐段流式返回。"""
    result = await service.summary(session_id, user, advice_message_id)
    return StreamingResponse(streaming.summary_events(result), media_type=streaming.MEDIA_TYPE,
                             headers=streaming.HEADERS)
