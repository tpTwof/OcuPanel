"""HTTP routes for authenticated conversations."""

from typing import Annotated

from fastapi import APIRouter, Header, UploadFile
from fastapi.responses import StreamingResponse

from common.deps import CurrentUser
from modules.chat import service, streaming
from modules.chat.chat_rules.router import router as rules_router
from modules.chat.schemas import MessageRequest, SessionRequest
from modules.chat.utils.router import router as personal_router

router = APIRouter()
Accept = Annotated[str, Header()]


@router.post("/patient/sessions", status_code=201)
async def create_session(body: SessionRequest, user: CurrentUser):
    return await service.create_dialogue(body, user)


@router.post("/patient/sessions/{session_id}/attachments", status_code=201)
def upload_attachments(session_id: str, files: list[UploadFile], user: CurrentUser):
    return service.upload(session_id, files, user)


@router.post("/patient/sessions/{session_id}/messages", response_model=None)
async def message(session_id: str, body: MessageRequest, user: CurrentUser, accept: Accept = ""):
    if streaming.MEDIA_TYPE in accept:
        await service.check_message_access(session_id, body, user)
        return StreamingResponse(
            streaming.message_events(lambda progress: service.submit_message(
                session_id, body, user, on_progress=progress,
            )),
            media_type=streaming.MEDIA_TYPE, headers=streaming.HEADERS,
        )
    return await service.submit_message(session_id, body, user)


@router.post("/patient/sessions/{session_id}/messages/{client_message_id}/cancel")
async def cancel(session_id: str, client_message_id: str, user: CurrentUser):
    return await service.cancel_turn(session_id, client_message_id, user)


router.include_router(rules_router)
router.include_router(personal_router)
