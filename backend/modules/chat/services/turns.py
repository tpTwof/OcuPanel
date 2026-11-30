"""消息提交、模型上下文、生成取消及回复保存。"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from typing import Any

from starlette.concurrency import run_in_threadpool

from core import config, db
from core.exceptions import ApplicationError
from modules.chat import agent as chat
from modules.chat.repositories import (
    sessions as sessions_repo,
    messages as messages_repo,
    assessments as assessments_repo,
    records as records_repo,
)
from modules.chat.llm import platform_client
from modules.chat.utils import signals, triage
from modules.chat.utils.message_input import (
    ADVICE_REQUESTS,
    GENERAL_EYE_COMPLAINT,
    GREETINGS,
    _answers_text,
    _has_assessment_context,
    _message_content,
)
from modules.chat.utils.reply import _card_followup, is_advice_message, select_reply
from modules.chat.schemas import MessageRequest
from modules.user.models import User

from modules.chat.services.access import _authorize, _ensure_writable
from modules.chat.services.assessment import (
    _retain_referral,
    _evaluate,
    _current_assessment,
)
from modules.chat.services.disclosure import AI_DISCLOSURE
from modules.chat.services.records import _store_material, _record_checks, _compare


logger = logging.getLogger(__name__)


async def submit_message(session_id: str, payload: MessageRequest, user: User | None,
                         guest_key: str | None, *,
                         on_progress: Callable[[chat.ReplyPhase], None] | None = None) -> dict[str, Any]:
    return await run_in_threadpool(submit, session_id, payload, user, guest_key, on_progress=on_progress)


async def check_message_access(session_id: str, payload: MessageRequest, user: User | None,
                               guest_key: str | None) -> None:

    await run_in_threadpool(check_access, session_id, payload, user, guest_key)


async def cancel_turn(session_id: str, client_message_id: str, user: User | None,
                      guest_key: str | None) -> dict[str, Any]:
    """停止回复（逻辑取消）：只落取消标志，不杀在途模型调用。"""
    return await run_in_threadpool(_cancel_turn, session_id, client_message_id, user, guest_key)


def _cancel_turn(session_id: str, client_message_id: str, user: User | None,
                 guest_key: str | None) -> dict[str, Any]:
    with db.transaction():
        _ensure_writable(_authorize(session_id, user, guest_key))
        status = messages_repo.request_cancel(session_id, client_message_id)
        if status is None:
            message = messages_repo.message_attempt(session_id, client_message_id)
            if message:
                return {
                    "session_id": session_id,
                    "client_message_id": client_message_id,
                    "status": message["status"],
                    "cancelled": False,
                }
            raise ApplicationError(status_code=404, detail="记录不存在")
    if status == "cancelling":
        # 正在执行的同步模型调用无法真正退出，只能保证迟到结果会被丢弃。
        raise ApplicationError(status_code=503, detail="无法确认模型调用已退出")
    return {
        "session_id": session_id,
        "client_message_id": client_message_id,
        "status": status,
        "cancelled": status == "cancelled",
    }


def _fingerprint(payload: MessageRequest) -> str:
    fields = payload.model_dump()
    for field in ("flags", "finish_assessment"):
        if not fields[field]:
            fields.pop(field)
    if fields["material_comparison"] is None:
        fields.pop("material_comparison")
    # 引用与更正是本轮输入的一部分：同一 client_message_id 换目标必须判为冲突。
    for field in ("quote_message_id", "corrects_message_id"):
        if not fields[field]:
            fields.pop(field)
    for check in fields["material_checks"]:
        if not check["corrected_text"]:
            check.pop("corrected_text")
    canonical = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_reference(session_id: str, payload: MessageRequest) -> dict[str, Any] | None:
    documents = {item["material_id"]: item for item in records_repo.list_materials(session_id)}
    for check in payload.material_checks:
        document = documents.get(check.material_id)
        if not document:
            raise ApplicationError(status_code=404, detail="记录不存在")
        lines = document["text"].splitlines()
        if check.line > len(lines) or not lines[check.line - 1].strip():
            raise ApplicationError(status_code=400, detail="核对项的行号无效")
    # get_message 带 session_id：跨会话、跨身份与不存在的目标都用同一句 404。
    for message_id, expected_role in ((payload.quote_message_id, None),
                                      (payload.corrects_message_id, "user")):
        if not message_id:
            continue
        target = messages_repo.get_message(session_id, message_id)
        if not target:
            raise ApplicationError(status_code=404, detail="记录不存在")
        if expected_role and target["role"] != expected_role:
            raise ApplicationError(status_code=422, detail="只能更正自己的原始描述")
    if payload.corrects_message_id and not payload.text.strip():
        raise ApplicationError(status_code=422, detail="更正须填写新的描述")
    if not payload.reply_to:
        return None
    message = messages_repo.get_message(session_id, payload.reply_to)
    if not message or message["role"] != "assistant":
        raise ApplicationError(status_code=404, detail="记录不存在")
    offered = {item["key"] for item in message["meta"].get("questions", [])}
    if payload.answers and not set(payload.answers) <= offered:
        raise ApplicationError(status_code=400, detail="回答与所引用的追问不一致")
    return message


def _validate_attachments(payload: MessageRequest, user: User | None,
                          guest_key: str | None) -> None:
    """附件引用最小校验：存在、归属当前身份、已确认（ready）才能带入消息。"""
    if not payload.attachment_ids:
        return
    from modules.files import service as files_service

    identity = files_service.Identity(
        user_id=user["id"] if user else None,
        guest_hash=files_service.guest_hash(guest_key) if guest_key else None,
    )
    for attachment_id in payload.attachment_ids:
        # 越权与不存在同码同文案，由 files 模块统一处理，这里不再重复判断。
        row = files_service.authorize_attachment(identity, attachment_id)
        if row["status"] != "ready":
            raise ApplicationError(status_code=422, detail="附件尚未确认，无法引用")


def _has_prior_guidance(session_id: str, card: dict[str, Any]) -> bool:
    return any(is_advice_message(message, card) or (
        message["card_id"] == card["card_id"] and message["kind"] == "emergency_guidance"
    ) for message in messages_repo.list_messages(session_id))


def _uses_reminder_fallback(text: str) -> bool:
    if not any(word in text for word in ("提醒", "日历")):
        return False
    extracted = signals.extract(text)
    return (
        extracted.active == {"followup_plan"}
        and not extracted.laterality_conflict
        and not GENERAL_EYE_COMPLAINT.search(text)
        and all(fact["key"] == "followup_plan" for fact in extracted.facts)
    )


def _has_assessment_update(session_id: str, text: str) -> bool:
    if not text:
        return False
    submitted = signals.extract(text)
    if _has_assessment_context(submitted):
        return True
    # 单独没有信号的短句也可能补全前文，例如「岁」或「刚才说错了」。
    current = assessments_repo.load_input(session_id)
    before = signals.extract(current["complaint"], current["answers"], current["flags"])
    after = signals.extract(f"{current['complaint']}\n{text}", current["answers"], current["flags"])
    return (before.active != after.active or before.primary_subject != after.primary_subject
            or before.laterality != after.laterality or before.laterality_conflict != after.laterality_conflict)


def check_access(session_id: str, payload: MessageRequest, user: User | None,
                 guest_key: str | None) -> None:

    with db.transaction(write=False):
        _ensure_writable(_authorize(session_id, user, guest_key))
        _validate_reference(session_id, payload)
        _validate_attachments(payload, user, guest_key)
        if payload.material_comparison:
            _compare(session_id, payload.material_comparison)


def _model_context(session_id: str, payload: MessageRequest, user: User | None,
                   guest_key: str | None, *, advice: bool) -> tuple[int, chat.TurnContext] | None:

    with db.transaction(write=False):
        _ensure_writable(_authorize(session_id, user, guest_key))
        previous = messages_repo.message_attempt(session_id, payload.client_message_id)
        if previous:
            if previous["request_hash"] != _fingerprint(payload):
                raise ApplicationError(status_code=409, detail="同一消息 ID 不能用于不同内容")
            if previous["status"] == "completed":
                return None
        reference = _validate_reference(session_id, payload)
        if payload.material_comparison:
            _compare(session_id, payload.material_comparison)
        term, emergency_request, symptom_text, answers = _message_content(payload, reference)
        if (emergency_request or term or payload.flags or payload.material_text
                or payload.material_checks or payload.material_comparison or not (payload.text or answers or advice)):
            return None
        current = assessments_repo.merge_input(assessments_repo.load_input(session_id), text=symptom_text, answers=answers, flags=payload.flags)
        extracted = signals.extract(current["complaint"], current["answers"], current["flags"])
        if advice and not _has_assessment_context(extracted):
            return None
        decision = triage.decide(extracted, generated_at="", max_questions=config.PATIENT_MAX_QUESTIONS)
        decision = _retain_referral(session_id, decision, extracted)
        if decision.level in {"emergency", "urgent"}:
            return None
        if not advice:
            card = assessments_repo.latest_card(session_id)
            if card and _card_followup(card, payload.text.rstrip("。！!？? ")) and _has_prior_guidance(session_id, card):
                return None
        messages = messages_repo.list_messages(session_id)
        active_turn = next((m for m in reversed(messages) if m["role"] == "assistant"
                            and m["meta"].get("card_delivery") != "reference"), None)
        prior_meta = active_turn["meta"] if active_turn else {}
        prior_question = prior_meta.get("chat_question") or {}
        referenced_question = (reference["meta"].get("chat_question") or {}) if reference else {}
        pending_question = prior_question if prior_question.get("key") not in extracted.answered else {}
        previous_advice_question = prior_question and prior_meta.get("source") == "model" and prior_meta.get(
            "advice_clarification", True,
        )
        if advice and previous_advice_question and not (symptom_text or answers):
            return None
        questions = {}
        if _has_assessment_context(extracted):
            questions = {item.key: item.question for item in decision.missing
                         if item.key != prior_question.get("key") and signals.ANSWER_SIGNALS.get(item.key) not in extracted.denials}
        if advice and not questions:
            return None
        cause_question = not advice and bool(chat.CAUSE_QUESTION.search(symptom_text))
        evidence_query = "" if advice else chat.education_query(
            symptom_text, extracted, cause_question=cause_question,
            continuing=bool(messages and messages[-1]["meta"].get("source") == "model_chat"
                            and messages[-1]["meta"].get("sources")),
        )
        context = chat.TurnContext(
            message=payload.text, answers=answers, referenced_question=referenced_question,
            history=chat.history(messages, payload.text), level=decision.level, facts=chat.session_facts(extracted),
            pending_question=pending_question, questions=questions, advice_requested=advice,
            cause_question=cause_question, evidence_query=evidence_query,
        )
        return assessments_repo.input_version(session_id), context


def submit(session_id: str, payload: MessageRequest, user: User | None,
           guest_key: str | None, *,
           on_progress: Callable[[chat.ReplyPhase], None] | None = None) -> dict[str, Any]:

    digest = _fingerprint(payload)
    short_text = payload.text.rstrip("。！!？? ")
    advice_text = short_text in ADVICE_REQUESTS
    finish_requested = payload.finish_assessment or advice_text
    strategy_version = None
    action = None
    chat_unavailable = False
    cancelled = False
    try:
        if config.PLATFORM_LLM_API_KEY:
            context = _model_context(session_id, payload, user, guest_key, advice=finish_requested)
            if context:
                strategy_version, turn_context = context
                messages_repo.start_turn(session_id, payload.client_message_id)
                try:
                    action = chat.decide_turn(platform_client(), turn_context, on_progress=on_progress)
                except Exception as error:
                    logger.warning("patient_agent_unavailable error_type=%s", type(error).__name__)
                    chat_unavailable = True
                    messages_repo.fail_turn(session_id, payload.client_message_id)
                else:
                    cancelled = messages_repo.complete_turn(session_id, payload.client_message_id)
                    if cancelled:
                        action = None
        with db.transaction():
            _ensure_writable(_authorize(session_id, user, guest_key))
            # 先校验引用目标与更正文字，避免把 422 误报成"没有输入"的 400。
            reference = _validate_reference(session_id, payload)
            _validate_attachments(payload, user, guest_key)
            if not any((payload.text, payload.answers, payload.material_text,
                        payload.material_checks, payload.material_comparison,
                        payload.flags, payload.finish_assessment)):
                raise ApplicationError(status_code=400, detail="请输入问题、回答追问或粘贴检查单文字")
            previous = messages_repo.message_attempt(session_id, payload.client_message_id)
            if previous:
                if previous["request_hash"] != digest:
                    raise ApplicationError(status_code=409, detail="同一消息 ID 不能用于不同内容")
                if previous["status"] == "completed":
                    return json.loads(previous["response"])
                messages_repo.remove_failed_attempt(session_id, payload.client_message_id)
            comparison = _compare(session_id, payload.material_comparison) if payload.material_comparison else None
            if strategy_version is not None and assessments_repo.input_version(session_id) != strategy_version:
                action = None
                chat_unavailable = False
            term, emergency_request, symptom_text, answers = _message_content(payload, reference)
            result = None
            followup = False
            card_answer = None
            assessment_update = bool(answers or payload.flags or _has_assessment_update(session_id, symptom_text))
            assessment_input = (answers or payload.material_text or payload.material_checks or payload.flags
                                or finish_requested or emergency_request or (comparison and symptom_text))
            reminder_request = action is None and not assessment_input and _uses_reminder_fallback(symptom_text)
            if finish_requested and not any((symptom_text, answers, payload.material_text,
                                             payload.material_checks, payload.flags)):
                result = _current_assessment(session_id)
            elif not assessment_input and not assessment_update:
                result = _current_assessment(session_id)
                followup = bool(
                    result and (result["card"]["level"] == "emergency" or short_text.lower() not in GREETINGS)
                    and _has_prior_guidance(session_id, result["card"])
                )
                if followup:
                    card_answer = _card_followup(result["card"], short_text)
                    if card_answer or short_text.isdecimal():
                        symptom_text = ""
            request_parts = [payload.text]
            if payload.answers:
                request_parts.append(_answers_text(payload.answers))
            if payload.material_text:
                request_parts.append("检查单原文：\n" + payload.material_text)
            check_labels = {"correct": "抄录正确", "uncertain": "无法核对", "corrected": "更正抄录"}
            if payload.material_checks:
                request_parts.extend(
                    f"资料 {check.material_id[:8]} 第 {check.line} 行 · {check_labels[check.status]}"
                    for check in payload.material_checks
                )
            if comparison:
                request_parts.append("对照已核对的两项眼压读数")
            if payload.flags:
                request_parts.append("急症选项：" + "、".join(signals.FLAG_LABELS[flag] for flag in payload.flags))
            if finish_requested and not advice_text:
                request_parts.append("给出建议")
            request_text = "\n".join(filter(None, request_parts))
            request = messages_repo.add_message(
                session_id, role="user", kind="input", text=request_text,
                client_message_id=payload.client_message_id, request_hash=digest,
                reply_to=payload.reply_to,
                meta={"input": payload.model_dump(), "attachment_ids": payload.attachment_ids},
                quote_message_id=payload.quote_message_id,
                corrects_message_id=payload.corrects_message_id,
            )
            _record_checks(session_id, payload, request["id"])
            material, analysis = None, None
            if payload.material_text:
                current = assessments_repo.load_input(session_id)
                complaint = "\n".join((current["complaint"], symptom_text))
                eye = signals.extract(complaint, current["answers"], current["flags"]).laterality
                material, analysis = _store_material(session_id, payload.material_text, eye)
            flags = [*payload.flags, "laterality_conflict"] if analysis and analysis["conflict"] else payload.flags
            current = assessments_repo.append_input(
                session_id, text=symptom_text, answers=answers, flags=flags,
            )
            if result is None:
                result = _evaluate(session_id).response
            else:
                result["session"] = sessions_repo.get_session(session_id)
            event = assessments_repo.latest_event(session_id)
            kind, text, delivery, question, source, sources = select_reply(
                payload, result, current, action=action,
                pending_question=isinstance(action, chat.ReviewedReply) and bool(turn_context.pending_question),
                finish_requested=finish_requested, emergency_request=emergency_request,
                assessment_input=bool(assessment_input), assessment_update=assessment_update,
                reminder_request=reminder_request, followup=followup, card_answer=card_answer,
                term=term, comparison=comparison, analysis=analysis, reference=reference,
                symptom_text=symptom_text, answers=answers, chat_unavailable=chat_unavailable,
                cancelled=cancelled,
            )
            reply = messages_repo.add_message(
                session_id, role="assistant", kind=kind, text=text,
                status="cancelled" if cancelled else "completed",
                reply_to=request["id"], card_id=result["card"]["card_id"],
                meta={"questions": result["questions"], "material_analysis": analysis,
                      "card_delivery": delivery, "chat_question": question,
                      "material_id": material["material_id"] if material else None,
                      "source": source, "degraded": result["degraded"],
                      "cancelled": cancelled,
                      "advice_clarification": finish_requested and source == "model",
                      "sources": sources, "event_id": event["id"],
                      "material_checks": [check.model_dump() for check in payload.material_checks],
                      "material_comparison": comparison,
                      "disclosure": AI_DISCLOSURE},
            )
            result.update({
                "session_id": session_id, "user_message": request, "assistant_message": reply,
                "messages": messages_repo.list_messages(session_id), "materials": records_repo.list_materials(session_id),
                "reminders": records_repo.list_reminders(session_id), "disclosure": AI_DISCLOSURE,
            })
            messages_repo.save_message_response(request["id"], result)
            return result
    except ApplicationError:
        raise
    except Exception:
        # 业务写入已全部回滚；只保存失败输入和固定错误码，允许同 ID 原内容重试。
        logger.error("patient_message_failed session_id=%s code=message_failed", session_id)
        with db.transaction():
            _ensure_writable(_authorize(session_id, user, guest_key))
            if not messages_repo.message_attempt(session_id, payload.client_message_id):
                messages_repo.add_message(
                    session_id, role="user", kind="input", text=payload.text or payload.material_text,
                    status="failed", client_message_id=payload.client_message_id, request_hash=digest,
                    meta={"error_code": "message_failed", "input": payload.model_dump()},
                    quote_message_id=payload.quote_message_id,
                    corrects_message_id=payload.corrects_message_id,
                )
        raise ApplicationError(status_code=503, detail="本条消息未完成评估，请重试；已有行动卡仍可查看") from None
