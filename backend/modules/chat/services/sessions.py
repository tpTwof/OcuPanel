"""创建问询会话、首次评估及复评。"""

from __future__ import annotations

import secrets
from typing import Any

from starlette.concurrency import run_in_threadpool

from core import db
from core.exceptions import ApplicationError
from modules.conversation import service as conversations
from modules.chat.repositories import sessions as sessions_repo, assessments as assessments_repo
from modules.chat.utils import signals
from modules.chat.utils.message_input import _answers_text
from modules.chat.schemas import ContinueRequest, IntakeRequest, SessionRequest
from modules.user.models import User

from modules.chat.services.access import _authorize, _ensure_writable
from modules.chat.services.assessment import (
    _evaluate,
    _record_legacy_turn,
    _explain_legacy_turn,
)
from modules.chat.services.disclosure import AI_DISCLOSURE
from modules.chat.services.records import _store_material


async def create_dialogue(payload: SessionRequest, user: User | None) -> dict[str, Any]:

    return await run_in_threadpool(create, payload, user)


def _title(text: str, flags: list[str]) -> str:
    if text.strip():
        compact = " ".join(text.split())
        return compact[:20] + ("…" if len(compact) > 20 else "")
    if flags:
        return signals.FLAG_LABELS.get(flags[0], flags[0])[:20]
    return "新的眼部问询"


def _create_owned_session(title: str, user: User | None,
                          guest_key: str | None) -> tuple[dict[str, Any], str | None]:
    key = None if user else guest_key or secrets.token_urlsafe(24)
    conversation = conversations.create_patient_conversation(user["id"], title) if user else None
    session = sessions_repo.create_session(
        user_id=user["id"] if user else None, guest_key=key, title=title,
        conversation_id=conversation["id"] if conversation else None,
    )
    return session, key


def _start(payload: IntakeRequest, user: User | None) -> dict[str, Any]:
    text = payload.text.strip()
    if not text and not payload.flags and not payload.answers and not payload.material_text:
        raise ApplicationError(status_code=400, detail="请先描述症状，或选择急症选项")

    with db.transaction():
        session, guest_key = _create_owned_session(
            _title(text or payload.material_text, payload.flags), user, payload.guest_key,
        )
        sid = session["session_id"]
        material, analysis = None, None
        if payload.material_text:
            eye = signals.extract(text, payload.answers, payload.flags).laterality
            material, analysis = _store_material(sid, payload.material_text, eye)
        flags = [*payload.flags, "laterality_conflict"] if analysis and analysis["conflict"] else payload.flags
        assessments_repo.append_input(sid, text=text, answers=payload.answers, flags=flags)
        assessment = _evaluate(sid)
        if material:
            assessment.response.update(material=material, material_analysis=analysis)
        parts = [text]
        if payload.answers:
            parts.append(_answers_text(payload.answers))
        if payload.flags:
            parts.append("急症短表单：" + "、".join(signals.FLAG_LABELS.get(flag, flag) for flag in payload.flags))
        if material:
            parts.append("检查单原文：\n" + material["text"])
        reply = _record_legacy_turn(
            assessment, session, "\n".join(filter(None, parts)), material=material, analysis=analysis,
        )
        assessment.response["guest_key"] = guest_key
    return _explain_legacy_turn(assessment, reply)


async def start(payload: IntakeRequest, user: User | None) -> dict[str, Any]:
    """开始问询并原子保存输入、行动卡和这轮消息。"""
    return await run_in_threadpool(_start, payload, user)


def _continue(session_id: str, payload: ContinueRequest, user: User | None,
              guest_key: str | None) -> dict[str, Any]:
    with db.transaction():
        session = _ensure_writable(_authorize(session_id, user, guest_key))
        if not payload.text and not payload.answers:
            raise ApplicationError(status_code=400, detail="请补充症状变化，或回答其中一项问题")
        assessments_repo.append_input(session_id, text=payload.text, answers=payload.answers)
        assessment = _evaluate(session_id)
        parts = [payload.text]
        if payload.answers:
            parts.append(_answers_text(payload.answers))
        reply = _record_legacy_turn(assessment, session, "\n".join(filter(None, parts)))
    return _explain_legacy_turn(assessment, reply)


async def continue_session(
    session_id: str, payload: ContinueRequest, user: User | None, guest_key: str | None,
) -> dict[str, Any]:
    """补充信息或复评。"""
    return await run_in_threadpool(_continue, session_id, payload, user, guest_key)


def create(payload: SessionRequest, user: User | None) -> dict[str, Any]:

    with db.transaction():
        session, key = _create_owned_session(payload.title, user, payload.guest_key)
    return {"session": session, "guest_key": key, "disclosure": AI_DISCLOSURE}
