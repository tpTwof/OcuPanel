"""Authenticated reminder, summary, and personal record routes."""

from typing import Annotated

from fastapi import APIRouter, Header, Response
from fastapi.responses import StreamingResponse

from common.deps import CurrentUser
from modules.chat import streaming
from modules.chat.utils import service
from modules.chat.utils.schemas import ReminderRequest

router = APIRouter()
Accept = Annotated[str, Header()]


@router.get("/patient/personal")
async def personal(response: Response, user: CurrentUser):
    response.headers["Cache-Control"] = "no-store"
    return await service.personal_records(user)


@router.post("/patient/sessions/{session_id}/reminders")
async def reminder(session_id: str, body: ReminderRequest, user: CurrentUser):
    return await service.add_reminder(session_id, body, user)


@router.get("/patient/sessions/{session_id}/summary", response_model=None)
@router.post("/patient/sessions/{session_id}/summary", response_model=None)
async def summary(session_id: str, user: CurrentUser, advice_message_id: str | None = None,
                  accept: Accept = ""):
    result = await service.summary(session_id, user, advice_message_id)
    if streaming.MEDIA_TYPE in accept:
        return StreamingResponse(streaming.summary_events(result), media_type=streaming.MEDIA_TYPE,
                                 headers=streaming.HEADERS)
    return result
