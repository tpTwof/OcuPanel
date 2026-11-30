"""Authenticated rule catalog and assessment compatibility routes."""

from fastapi import APIRouter

from common.deps import CurrentUser
from core import db
from core.exceptions import ApplicationError
from modules.chat import service as chat
from modules.chat.chat_rules.safety_rules import EMERGENCY_GUIDE, RULE_VERSION, rule_catalog
from modules.chat.chat_rules.schemas import ContinueRequest, IntakeRequest
from modules.chat.models import AI_DISCLOSURE, PLATFORM_LIMITS
from modules.chat.schemas import MessageRequest, SessionRequest

router = APIRouter()


@router.get("/patient/rules")
async def rules(user: CurrentUser):
    return {"version": RULE_VERSION, "rules": rule_catalog()}


@router.get("/patient/safety")
async def safety_options(user: CurrentUser):
    return {"guide": EMERGENCY_GUIDE, "rules_version": RULE_VERSION,
            "disclosure": AI_DISCLOSURE, "limits": PLATFORM_LIMITS}


@router.post("/patient/intake")
async def intake(body: IntakeRequest, user: CurrentUser):
    if not (body.text or body.answers or body.flags):
        raise ApplicationError(400, "请描述症状或选择急症选项")
    request = chat._validated(MessageRequest, {
        **body.model_dump(), "client_message_id": db.new_id(), "finish_assessment": True,
    })
    title = " ".join(body.text.split())[:60]
    session = await chat.create_dialogue(SessionRequest(title=title) if title else SessionRequest(), user)
    return await chat.submit_message(session["session"]["session_id"], request, user)


@router.post("/patient/sessions/{session_id}/answers")
@router.post("/patient/sessions/{session_id}/reassess")
async def answer(session_id: str, body: ContinueRequest, user: CurrentUser):
    request = chat._validated(MessageRequest, {
        **body.model_dump(), "client_message_id": db.new_id(), "finish_assessment": True,
    })
    return await chat.submit_message(session_id, request, user)
