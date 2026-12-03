"""HTTP routes for authenticated conversations."""

from fastapi import APIRouter, UploadFile
from fastapi.responses import StreamingResponse

from common.deps import CurrentUser
from modules.chat import service, streaming
from modules.chat.schemas import MessageRequest, SessionRequest
from modules.chat.utils.router import router as personal_router

router = APIRouter()


@router.post("/patient/sessions", status_code=201)
async def create_session(body: SessionRequest, user: CurrentUser):
    return await service.create_dialogue(body, user)


@router.post("/patient/sessions/{session_id}/attachments", status_code=201)
def upload_attachments(session_id: str, files: list[UploadFile], user: CurrentUser):
    return service.upload(session_id, files, user)


@router.post("/patient/sessions/{session_id}/messages", response_model=None)
async def message(session_id: str, body: MessageRequest, user: CurrentUser):
    """一轮对话。回复一律逐段流式返回（NDJSON）。"""
    await service.check_message_access(session_id, body, user)

    async def turn(text, progress):
        return await service.submit_message(session_id, body, user, on_text=text, on_progress=progress)

    return StreamingResponse(
        streaming.message_events(turn),
        media_type=streaming.MEDIA_TYPE, headers=streaming.HEADERS,
    )


@router.post("/patient/sessions/{session_id}/messages/{client_message_id}/cancel")
async def cancel(session_id: str, client_message_id: str, user: CurrentUser):
    return await service.cancel_turn(session_id, client_message_id, user)


router.include_router(personal_router)
