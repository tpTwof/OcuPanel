"""Authenticated conversation lifecycle and persistence."""

from __future__ import annotations

import hashlib
import io
import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import PureWindowsPath
from typing import Any
from zipfile import BadZipFile, ZipFile

from fastapi import UploadFile
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from core import db
from core.exceptions import ApplicationError
from modules.chat import agent, repository
from modules.chat.chat_rules import repository as assessment_records
from modules.chat.chat_rules import service as rules
from modules.chat.chat_rules.safety_rules import RULE_VERSION as RULE_VERSION
from modules.chat.llm import LLMUnavailable, platform_client
from modules.chat.models import AI_DISCLOSURE as AI_DISCLOSURE, PLATFORM_LIMITS as PLATFORM_LIMITS
from modules.chat.schemas import AdviceReply, ChatReply, MessageRequest, SessionRequest
from modules.chat.tools import TurnTools
from modules.chat.utils import repository as personal_records
from modules.conversation import service as conversations
from modules.files import service as files
from modules.files.repository import list_session_attachments
from modules.user.models import User

EXPORT_SCHEMA_VERSION = 1
logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _authorize(session_id: str, user: User | None) -> dict[str, Any]:
    if not user:
        raise ApplicationError(401, "未登录")
    session = repository.get_session(session_id)
    if not session or session["user_id"] != user["id"]:
        raise ApplicationError(404, "记录不存在")
    return session


def _ensure_writable(session: dict[str, Any]) -> dict[str, Any]:
    if session.get("archived_at"):
        raise ApplicationError(409, "请先恢复归档对话")
    return session


def _identity_key(user: User | None) -> dict[str, str]:
    return {"user": user["id"]} if user else {}


def _validated(model: type[BaseModel], raw: dict[str, Any]) -> Any:
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        detail = [
            {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
            for item in exc.errors()
        ]
        raise ApplicationError(422, detail) from None


def create(payload: SessionRequest, user: User) -> dict[str, Any]:
    with db.transaction():
        conversation = conversations.create_patient_conversation(user["id"], payload.title)
        session = repository.create_session(
            user_id=user["id"], guest_key=None, title=payload.title, conversation_id=conversation["id"],
        )
    return {"session": session, "disclosure": AI_DISCLOSURE}


async def create_dialogue(payload: SessionRequest, user: User) -> dict[str, Any]:
    return await run_in_threadpool(create, payload, user)


def _fingerprint(payload: MessageRequest) -> str:
    fields = payload.model_dump(exclude_defaults=True)
    canonical = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_input(session_id: str, payload: MessageRequest, user: User) -> dict | None:
    _ensure_writable(_authorize(session_id, user))
    for attachment_id in payload.attachment_ids:
        files.chat_attachment(user["id"], session_id, attachment_id)
    reference = None
    for message_id, expected_role in (
        (payload.quote_message_id, None), (payload.corrects_message_id, "user"), (payload.reply_to, "assistant"),
    ):
        if message_id:
            reference = repository.get_message(session_id, message_id)
            if not reference or (expected_role == "assistant" and reference["role"] != expected_role):
                raise ApplicationError(404, "记录不存在")
            if expected_role == "user" and (reference["role"] != "user" or not payload.text):
                raise ApplicationError(422, "只能更正自己的原始描述，且须填写更正内容")
    if payload.reply_to and payload.answers:
        questions = reference["meta"].get("questions", [])
        if not payload.answers.keys() <= {question["key"] for question in questions}:
            raise ApplicationError(400, "回答与所引用的追问不一致")
    if not any((payload.text, payload.answers, payload.flags, payload.finish_assessment, payload.attachment_ids)):
        raise ApplicationError(400, "请输入问题或上传文件")
    return reference


async def check_message_access(session_id: str, payload: MessageRequest, user: User) -> None:
    await run_in_threadpool(_validate_input, session_id, payload, user)


async def submit_message(session_id: str, payload: MessageRequest, user: User, *,
                         on_progress: Callable[[agent.ReplyPhase], None] | None = None) -> dict[str, Any]:
    return await run_in_threadpool(submit, session_id, payload, user, on_progress=on_progress)


def submit(session_id: str, payload: MessageRequest, user: User, *,
           on_progress: Callable[[agent.ReplyPhase], None] | None = None) -> dict[str, Any]:
    client_id = payload.client_message_id
    digest = _fingerprint(payload)
    with db.transaction():
        reference = _validate_input(session_id, payload, user)
        previous = repository.message_attempt(session_id, client_id)
        if previous:
            if previous["request_hash"] != digest:
                raise ApplicationError(409, "同一消息 ID 不能用于不同内容")
            if previous["status"] == "completed":
                return json.loads(previous["response"])
        state = repository.get_turn(session_id, client_id)
        if state and state["status"] in {"generating", "cancelling"}:
            raise ApplicationError(409, "该消息正在生成")
        messages = repository.list_messages(session_id)
        attachments = list_session_attachments(session_id)
        version = assessment_records.input_version(session_id)
        repository.start_turn(session_id, client_id)

    try:
        client = platform_client()
        if client is None:
            raise LLMUnavailable("平台模型不可用")
        raw_inputs = (payload.text, *(entry["text"] for entry in messages if entry["role"] == "user"))
        tools = TurnTools(user["id"], session_id, payload, raw_inputs, client)
        response = agent.decide_turn(tools, messages, attachments, reference, on_progress)
        with db.transaction():
            session = _ensure_writable(_authorize(session_id, user))
            if not repository.complete_turn(session_id, client_id):
                if assessment_records.input_version(session_id) != version:
                    raise ApplicationError(409, "对话已有新信息，请重试")
                return _save_reply(session, payload, digest, tools, response, attachments)
        raise ApplicationError(409, "回复已取消")
    except ApplicationError:
        repository.fail_turn(session_id, client_id)
        raise
    except Exception as error:
        repository.fail_turn(session_id, client_id)
        logger.warning("patient_generation_failed error_type=%s", type(error).__name__)
        raise ApplicationError(503, "在线助手暂时无法生成回复，请重试") from None


def _save_reply(session: dict, payload: MessageRequest, digest: str, tools: TurnTools,
                response: ChatReply | AdviceReply, attachments: list[dict]) -> dict[str, Any]:
    session_id = session["session_id"]
    advice = isinstance(response, AdviceReply)
    symptoms = tools.symptoms if tools.assessment else response.symptoms
    if symptoms or payload.answers or payload.flags:
        assessment_records.append_input(session_id, text=symptoms, answers=payload.answers, flags=payload.flags)
    assessment = rules.save_evaluation(session_id) if tools.assessment else {}
    card = assessment.get("card")
    repository.remove_failed_attempt(session_id, payload.client_message_id)
    submitted = repository.add_message(
        session_id, role="user", kind="input",
        text=payload.text or ("给我建议" if advice else "发送了一份资料"),
        meta={"input": payload.model_dump(exclude_defaults=True), "attachment_ids": payload.attachment_ids},
        reply_to=payload.reply_to, client_message_id=payload.client_message_id,
        request_hash=digest, quote_message_id=payload.quote_message_id,
        corrects_message_id=payload.corrects_message_id,
    )
    meta: dict[str, Any] = {"source": "model_chat", "disclosure": AI_DISCLOSURE}
    if advice:
        meta.update(advice=response.model_dump(), card_delivery="final")
    elif response.question:
        meta["chat_question"] = {"question": response.question}
        meta["questions"] = assessment.get("questions", [])
    assistant = repository.add_message(
        session_id, role="assistant", kind="advice" if advice else "conversation",
        text=response.as_text() if advice else response.text,
        reply_to=submitted["id"], card_id=card["card_id"] if card else None, meta=meta,
    )
    if session.get("conversation_id"):
        for message in (submitted, assistant):
            conversations.append_message(session["user_id"], session["conversation_id"],
                                         message["role"], message["text"])
    result = {
        **assessment, "session": repository.get_session(session_id), "session_id": session_id,
        "user_message": submitted, "assistant_message": assistant,
        "messages": repository.list_messages(session_id), "attachments": attachments,
        "reminders": personal_records.list_reminders(session_id), "disclosure": AI_DISCLOSURE,
    }
    repository.save_message_response(submitted["id"], result)
    return result


def _cancel_turn(session_id: str, client_message_id: str, user: User) -> dict[str, Any]:
    with db.transaction():
        _ensure_writable(_authorize(session_id, user))
        status = repository.request_cancel(session_id, client_message_id)
        if status is None:
            raise ApplicationError(404, "记录不存在")
    if status == "cancelling":
        raise ApplicationError(503, "无法确认模型调用已退出")
    return {"session_id": session_id, "client_message_id": client_message_id,
            "status": status, "cancelled": status in {"cancelling", "cancelled"}}


async def cancel_turn(session_id: str, client_message_id: str, user: User) -> dict[str, Any]:
    return await run_in_threadpool(_cancel_turn, session_id, client_message_id, user)


def _page_count(name: str, data: bytes) -> int:
    suffix = PureWindowsPath(name).suffix.lower()
    if suffix in {".txt", ".md", ".csv"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ApplicationError(422, "文本文件需要使用 UTF-8 编码") from None
        if not text.strip() or any(ord(c) < 32 and c not in "\r\n\t" for c in text):
            raise ApplicationError(422, "无法读取文本文件")
        return 1
    if suffix == ".docx":
        try:
            with ZipFile(io.BytesIO(data)) as document:
                required = {"[Content_Types].xml", "word/document.xml"}
                if required.issubset(document.namelist()):
                    return 1
        except BadZipFile:
            pass
        raise ApplicationError(422, "无法读取 Word 文档")
    if suffix in {".pdf", ".png", ".jpg", ".jpeg"}:
        return files.validate_file(data, name)
    raise ApplicationError(415, "支持 PDF、DOCX、TXT、Markdown、CSV、JPEG 和 PNG")


def upload(session_id: str, uploads: list[UploadFile], user: User) -> dict:
    _ensure_writable(_authorize(session_id, user))
    if not 1 <= len(uploads) <= 10:
        raise ApplicationError(422, "每次可选择 1 至 10 个文件")
    validated = []
    total = 0
    for item in uploads:
        name = PureWindowsPath(item.filename or "").name
        data = item.file.read(files.MAX_BYTES + 1)
        total += len(data)
        if len(data) > files.MAX_BYTES or total > 25 * 1024 * 1024:
            raise ApplicationError(413, "单个文件最多 10 MiB，每次合计最多 25 MiB")
        validated.append((name, data, _page_count(name, data)))

    identity = files.Identity(user_id=user["id"], guest_hash=None)
    with db.transaction():
        _ensure_writable(_authorize(session_id, user))
        for name, data, pages in validated:
            files.store_attachment(identity, session_id, name, data, pages)
        return {"attachments": list_session_attachments(session_id)}
