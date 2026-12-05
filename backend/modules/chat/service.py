"""Authenticated conversation lifecycle and persistence."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from contextlib import ExitStack
from datetime import datetime
from threading import Lock
from time import monotonic
from typing import Any

from fastapi import UploadFile
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from core import config, db
from core.exceptions import ApplicationError
from modules.chat import agent, repository, transcript
from modules.chat.cancellation import TurnCancelled, TurnSignal, signal_cancel, turn_is_active
from modules.chat.llm import LLMUnavailable, platform_client
from modules.chat.models import AI_DISCLOSURE as AI_DISCLOSURE, PLATFORM_LIMITS as PLATFORM_LIMITS
from modules.chat.schemas import MessageRequest, SessionRequest
from modules.chat.tool_guard import ToolGuardMiddleware, TurnPolicy
from modules.chat.tools import VISION_STEP_PREFIX, TurnTools
from modules.chat.utils import repository as personal_records
from modules.conversation import service as conversations
from modules.files import formats, service as files
from modules.files.repository import list_session_attachments
from modules.fundus_research import glaucoma
from modules.fundus_research.catalog import FUNDUS_SKILLS, label_for
from modules.fundus_research.chat import confirm_patient_result, wait_for_research
from modules.fundus_research.service import TASK as RETINOPATHY_TASK
from modules.user.models import User

EXPORT_SCHEMA_VERSION = 1
_MAX_CHAT_PROGRESS_EVENTS = 8
# 点了「给我建议」却没写正文时，这一轮按这句话发出并保存。
ADVICE_REQUEST_TEXT = "给我一份建议"
logger = logging.getLogger(__name__)


class _ChatProgress:
    """Bound the public stages for one turn, including parallel tool calls."""

    def __init__(self, on_progress: Callable[[str], None] | None,
                 on_text: Callable[[str], None] | None) -> None:
        self._on_progress = on_progress
        self._on_text = on_text
        self._lock = Lock()
        self._started_text = False
        self._seen: set[str] = set()
        self.saved: list[str] = []
        # 模型已写出的正文片段；停止时作为续写的断点。
        self.written: list[str] = []
        self.check_cancel: Callable[[], None] | None = None
    def report(self, stage: str, *, save: bool = True) -> None:
        with self._lock:
            if self._started_text or stage in self._seen or len(self._seen) >= _MAX_CHAT_PROGRESS_EVENTS:
                return
            self._seen.add(stage)
            line = stage + "\n"
            if save:
                self.saved.append(line)
            if self._on_progress:
                try:
                    self._on_progress(line)
                except Exception as error:
                    logger.warning("chat_progress_failed error_type=%s", type(error).__name__)

    def text(self, text: str) -> None:
        # 先检查停止再转发：停止后不会再有新的正文发给客户端或写入断点。
        if self.check_cancel:
            self.check_cancel()
        with self._lock:
            if not self._started_text and text.strip():
                self._started_text = True
            self.written.append(text)
            if self._on_text:
                self._on_text(text)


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
    # resume 是传输提示，不是内容：同一消息在失败后带 resume 重发仍视为同一请求。
    fields = payload.model_dump(exclude_defaults=True)
    fields.pop("resume", None)
    canonical = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _with_request_text(payload: MessageRequest) -> MessageRequest:
    """点「给我建议」可以不写正文：补上一句，模型看到的和记下来的都是它。"""
    if payload.text or not payload.want_advice:
        return payload
    return payload.model_copy(update={"text": ADVICE_REQUEST_TEXT})


def _restore_resume(payload: MessageRequest, run: dict | None) -> MessageRequest:
    """用 run 里的请求快照补回原话与附件；没有快照就按新消息处理。"""
    snapshot = (run or {}).get("state", {}).get("request") or {}
    if not snapshot:
        return payload
    fields = ("text", "attachment_ids", "want_advice", "skill", "quote_message_id", "corrects_message_id")
    updates = {field: snapshot[field] for field in fields if field in snapshot and not getattr(payload, field)}
    return payload.model_copy(update=updates) if updates else payload


def _validate_input(session_id: str, payload: MessageRequest, user: User) -> dict | None:
    _ensure_writable(_authorize(session_id, user))
    attachment_formats = []
    for attachment_id in payload.attachment_ids:
        attachment = files.chat_attachment(user["id"], session_id, attachment_id)
        if payload.skill:
            attachment_formats.append(formats.file_format(attachment["file_name"]))
    if payload.skill in FUNDUS_SKILLS and (
        len(attachment_formats) != 1
        or attachment_formats[0].kind != "image" or not attachment_formats[0].single_upload
    ):
        raise ApplicationError(422, "眼底分析需要一张 JPEG 或 PNG 图片")
    if payload.skill == "ocr" and (
        not attachment_formats or any(fmt.kind not in {"image", "pdf"} for fmt in attachment_formats)
    ):
        raise ApplicationError(422, "OCR 识别需要图片或 PDF 附件")
    reference = None
    for message_id, expected_role in (
        (payload.quote_message_id, None), (payload.corrects_message_id, "user"),
    ):
        if message_id:
            reference = repository.get_message(session_id, message_id)
            if not reference:
                raise ApplicationError(404, "记录不存在")
            if expected_role and (reference["role"] != expected_role or not payload.text):
                raise ApplicationError(422, "只能更正自己的原始描述，且须填写更正内容")
    if not any((payload.text, payload.attachment_ids)):
        # 正文由 _with_request_text 补齐，走到这里说明既没输入也没资料。
        raise ApplicationError(400, "请输入问题或上传文件")
    return reference


async def check_message_access(session_id: str, payload: MessageRequest, user: User) -> None:
    await run_in_threadpool(_check_message_access, session_id, payload, user)


def _check_message_access(session_id: str, payload: MessageRequest, user: User) -> None:
    # 访问校验也要先补回 resume 快照，否则只有 client_message_id 的恢复请求会被判成空输入。
    payload = _with_request_text(payload)
    if payload.resume:
        payload = _restore_resume(payload, repository.get_run(session_id, payload.client_message_id))
    _validate_input(session_id, payload, user)


async def submit_message(session_id: str, payload: MessageRequest, user: User, *,
                         on_text: Callable[[str], None] | None = None,
                         on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    return await run_in_threadpool(submit, session_id, payload, user, on_text=on_text, on_progress=on_progress)


def _advice_turn(payload: MessageRequest, messages: list[dict]) -> bool:
    """建议追问之间允许先处理一条资料技能。"""
    if payload.skill:
        return False
    if payload.want_advice:
        return True
    last = next((item for item in reversed(messages)
                 if item["role"] == "assistant" and not item["meta"].get("attachment_skill")), None)
    return bool(last and last["meta"].get("advice_pending"))


def _cached_step(run_id: str | None, step_key: str) -> dict | None:
    """技能步骤已完成就直接复用，避免重复付视觉模型的费用。"""
    if not run_id:
        return None
    for step in repository.list_steps(run_id):
        if step["step_key"] == step_key and step["status"] == "done":
            return step["output"]
    return None


def _readable_attachments(attachments: list[dict], messages: list[dict],
                          selected_ids: set[str]) -> list[dict]:
    history_ids = {
        attachment_id
        for message in messages if message["role"] == "user"
        for attachment_id in message["meta"].get("attachment_ids", [])
    }
    visible = selected_ids | history_ids
    return [
        {**item, "scope": "current" if item["attachment_id"] in selected_ids else "history"}
        for item in attachments if item["attachment_id"] in visible
    ]


def _record_skill_step(run_id: str | None, step_key: str, output: dict) -> None:
    if run_id:
        repository.record_step(run_id, step_key, "skill", step_key, output)


def _skill_results(payload: MessageRequest, attachments: list[dict], tools: TurnTools,
                   run_id: str | None = None,
                   progress: Callable[[str], None] | None = None,
                   check_cancel: Callable[[], None] | None = None) -> list[dict] | None:
    check = check_cancel or (lambda: None)
    if payload.skill in FUNDUS_SKILLS:
        attachment_id, = payload.attachment_ids
        step_key = f"{payload.skill}:{attachment_id}"
        cached = _cached_step(run_id, step_key)
        if cached is not None:
            return [cached]
        logger.info("chat_attachment_skill skill=fundus")
        check()
        options = {"progress": progress} if progress else {}
        if payload.skill != "fundus":
            options["skill"] = payload.skill
        result = tools.inspect_image(attachment_id, **options)
        if "image_type" in result:
            result["image_type_label"] = {
                "fundus": "已确认是单眼彩色眼底照",
                "other": "确认不是单眼彩色眼底照",
                "uncertain": "暂无法确认是否为单眼彩色眼底照",
            }[result["image_type"]]
        _record_skill_step(run_id, step_key, result)
        return [result]
    if payload.skill == "ocr":
        match = re.search(r"(?:第\s*)?(\d{1,6})\s*页|\bpage\s+(\d{1,6})\b", payload.text, re.IGNORECASE)
        page = int(match.group(1) or match.group(2)) if match else 1
        logger.info("chat_attachment_skill skill=ocr attachments=%d", len(attachments))
        results = []
        for item in attachments:
            page_number = page if formats.file_format(item["file_name"]).kind == "pdf" else 1
            step_key = f"ocr:{item['attachment_id']}:{page_number}"
            cached = _cached_step(run_id, step_key)
            if cached is not None:
                results.append(cached)
                continue
            if progress:
                progress("正在识别上传资料。")
            check()
            result = tools.ocr(item["attachment_id"], page_number)
            _record_skill_step(run_id, step_key, result)
            results.append(result)
        return results
    return None


def submit(session_id: str, payload: MessageRequest, user: User, *,
           on_text: Callable[[str], None] | None = None,
           on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    with ExitStack() as resources:
        return _submit(session_id, payload, user, resources, on_text, on_progress)


def _submit(session_id: str, payload: MessageRequest, user: User, resources: ExitStack,
            on_text: Callable[[str], None] | None,
            on_progress: Callable[[str], None] | None) -> dict[str, Any]:
    payload = _with_request_text(payload)
    client_id = payload.client_message_id
    with db.transaction():
        existing_run = repository.get_run(session_id, client_id)
        if payload.resume:
            # 刷新或换设备后前端只需发送原消息 ID。
            payload = _restore_resume(payload, existing_run)
        reference = _validate_input(session_id, payload, user)
        digest = _fingerprint(payload)
        previous = repository.message_attempt(session_id, client_id)
        if previous:
            if previous["request_hash"] != digest:
                raise ApplicationError(409, "同一消息 ID 不能用于不同内容")
            if previous["status"] == "completed":
                replayed = json.loads(previous["response"])
                # 重试也要把正文交出去一次，客户端的"delta 拼接 == 正文"在任何一轮都成立。
                if on_text and replayed["assistant_message"]["text"]:
                    on_text(replayed["assistant_message"]["text"])
                return replayed
        state = repository.get_turn(session_id, client_id)
        if state and state["status"] in {"generating", "cancelling"}:
            # 进程崩溃会留下永远进行中的轮：超过阈值没有心跳就允许同一 ID 接管。
            cutoff = db.now() - config.CHAT_TURN_STALE_SECONDS
            if turn_is_active(session_id, client_id) or not repository.claim_stale_turn(session_id, client_id, cutoff):
                raise ApplicationError(409, "该消息正在生成")
        messages = repository.list_messages(session_id)
        attachments = list_session_attachments(session_id, owner_user_id=user["id"])
        advice = _advice_turn(payload, messages)
        flow = "advice" if advice else payload.skill or "chat"
        snapshot = {"request": payload.model_dump(exclude={"resume", "client_message_id"}, exclude_defaults=True)}
        previous_request = (existing_run or {}).get("state", {}).get("request")
        if previous_request:
            # 存量快照可以含显式默认值，按与新请求相同的序列化方式比较。
            stored_request = MessageRequest.model_construct(**previous_request).model_dump(
                exclude={"resume", "client_message_id"}, exclude_defaults=True,
            )
            if stored_request != snapshot["request"]:
                raise ApplicationError(409, "同一消息 ID 不能用于不同内容")
        repository.start_turn(session_id, client_id)
        run = repository.create_run(session_id, client_id, flow, state=snapshot)
        # 停止端点也用写事务，看到 generating 时信号一定已注册。
        signal = resources.enter_context(TurnSignal(session_id, client_id))

    run_id = run["run_id"]
    partial = (run["state"].get("partial_text") or "") if payload.resume else ""
    chat_progress: _ChatProgress | None = None
    try:
        signal.check()
        steps = repository.list_steps(run_id)
        run_context = _run_context(run, steps, partial) if steps or payload.resume else None
        policy = TurnPolicy()
        history_messages = None
        if not payload.skill:
            history_messages, history_stats = transcript.select_history(messages, payload.text)
            logger.info(
                "chat_context turns_total=%d turns_kept=%d excerpted=%d dropped=%d tokens=%d budget=%d",
                history_stats["turns_total"], history_stats["turns_kept"],
                history_stats["turns_excerpted"], history_stats["turns_dropped"],
                history_stats["tokens"], history_stats["budget_tokens"],
            )
        client = platform_client()
        if client is None:
            raise LLMUnavailable("平台模型不可用")
        vision_cache = {step["step_key"]: step["output"] for step in steps
                        if step["status"] == "done" and step["step_key"].startswith(VISION_STEP_PREFIX)}
        tools = TurnTools(
            user["id"], session_id, client, policy=policy, vision_cache=vision_cache,
            vision_calls=len(vision_cache),
            record_vision=lambda key, output: _record_skill_step(run_id, key, output),
        )
        by_id = {item["attachment_id"]: item for item in attachments}
        selected = [by_id[attachment_id] for attachment_id in payload.attachment_ids if attachment_id in by_id]
        visible = [] if payload.skill else _readable_attachments(attachments, messages, set(payload.attachment_ids))
        policy.document_ids = frozenset(item["attachment_id"] for item in visible
                                        if item["file_kind"] in {"pdf", "document", "spreadsheet", "text"})
        policy.image_ids = frozenset(item["attachment_id"] for item in visible
                                     if item["file_kind"] in {"pdf", "image"})
        policy.check_cancel = signal.check
        if run_id:
            policy.on_step = _step_recorder(run_id)
        is_fundus = payload.skill in FUNDUS_SKILLS
        bound = () if is_fundus else tools.bind(
            policy.document_ids,
            policy.image_ids,
            original_question=payload.text,
            referenced_question=reference["text"] if reference and reference["role"] == "user" else "",
        )
        progress_chunks: list[str] = []

        def report_progress(text: str) -> None:
            progress_chunks.append(text)
            if on_progress:
                on_progress(text)

        chat_progress = _ChatProgress(on_progress, on_text)
        chat_progress.check_cancel = signal.check
        progress = report_progress if is_fundus else chat_progress.report
        if not is_fundus:
            policy.on_progress = chat_progress.report
            if payload.resume and run_context:
                chat_progress.report("正在续接上次未完成的请求。", save=False)
        patient_result = None
        additional_results = []
        approved_reply = None
        vision_model = getattr(client, "model", None) or config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL
        if not isinstance(vision_model, str):
            vision_model = config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL
        skill_results = (_skill_results(payload, selected, tools, run_id, progress, signal.check)
                         if payload.skill else None)
        if is_fundus:
            findings, = skill_results
            checks = _fundus_checks(findings)
            if checks:
                deadline = monotonic() + 70
                replies = []
                for task, check in checks.items():
                    result = _finish_fundus(
                        check, payload, tools, run_id, progress,
                        deadline=deadline, vision_model=vision_model, check_cancel=signal.check,
                    )
                    record = _fundus_release_record(result)
                    if task == RETINOPATHY_TASK:
                        patient_result = record
                    elif record:
                        additional_results.append({"task": task, **record})
                    replies.append(_fundus_item_text(label_for(task), result))
            if checks and (len(checks) > 1 or payload.skill != "fundus"):
                if payload.skill != "fundus":
                    replies.insert(0, FUNDUS_SKILLS[payload.skill][0])
                approved_reply = "\n\n".join(replies)
                skill_results = [{"approved_reply": approved_reply}]
            elif checks:
                if result["research_status"] == "retry":
                    approved_reply = replies[0]
                    skill_results = [{"approved_reply": approved_reply}]
                else:
                    approved_reply = result.get("approved_reply")
                    skill_results = [result]
            elif findings.get("input_kind") == "report_image":
                approved_reply = "这张图看起来是检查单或报告截图。请上传一张单眼彩色眼底原图进行分析。"
                skill_results = [{"approved_reply": approved_reply}]
            elif findings.get("eligible_for_fundus_review"):
                skill_results = [{"research_status": "unavailable"}]
            else:
                skill_results = [{key: value for key, value in findings.items() if key != "name"}]
        if approved_reply:
            # 固定的核准文案从头生成并校验，不能拼接上一轮的片段。
            partial = ""
            if run_context:
                run_context.pop("continue_from", None)
        model_messages = agent.build_messages(
            messages, payload, visible, reference, skill_results=skill_results,
            run_context=run_context, history_messages=history_messages,
        )
        signal.check()
        if not is_fundus:
            chat_progress.report("正在生成回复…", save=False)
        if partial:
            # 先把断点前的正文原样交出去，客户端的“delta 拼接 == 正文”仍成立。
            chat_progress.text(partial)
        text = client.stream_reply(
            model_messages,
            system=agent.system_prompt(advice, payload.skill, continuing=bool(partial)),
            tools=bound,
            on_text=None if approved_reply else chat_progress.text,
            middleware=[ToolGuardMiddleware(policy, bound)],
        )
        if partial:
            text = partial + text
        if approved_reply:
            if text.strip() != approved_reply:
                raise LLMUnavailable("眼底患者结果与核准文案不一致")
            text = approved_reply
        saved_progress = "".join(progress_chunks if is_fundus else chat_progress.saved)
        with db.transaction():
            session = _ensure_writable(_authorize(session_id, user))
            signal.check()
            if repository.complete_turn(session_id, client_id):
                raise TurnCancelled(text)
            results_to_confirm = ([patient_result] if patient_result else []) + additional_results
            for result in results_to_confirm:
                confirm_patient_result(
                    user["id"], session_id, payload.attachment_ids[0], result,
                    vision_model=vision_model,
                )
            saved = _save_reply(session, payload, digest, text, attachments, advice,
                                degraded=policy.degraded, run_id=run_id, patient_result=patient_result,
                                additional_results=additional_results,
                                analysis_progress=saved_progress)
    except Exception as error:
        with db.transaction():
            turn = repository.get_turn(session_id, client_id)
            stopped = isinstance(error, TurnCancelled) or bool(turn and turn["cancel_requested"])
            written = (error.partial if isinstance(error, TurnCancelled) else "")
            if stopped:
                sent = "".join(chat_progress.written) if chat_progress else ""
                written = written or sent or partial
                if turn:
                    repository.force_cancel_turn(session_id, client_id)
                repository.finish_run(session_id, client_id, "cancelled", {"partial_text": written})
            else:
                repository.fail_turn(session_id, client_id)
                checkpoint = {"partial_text": partial} if payload.resume else None
                repository.finish_run(session_id, client_id, "failed", checkpoint)
        if stopped:
            raise TurnCancelled(written) from None
        if isinstance(error, ApplicationError):
            raise
        # 上游错误正文可能回显请求内容，日志只保留异常类型和数值状态。
        source = error.__cause__ or error
        upstream_status = getattr(source, "status_code", None)
        logger.warning(
            "patient_generation_failed error_type=%s upstream_type=%s upstream_status=%s",
            type(error).__name__, type(source).__name__,
            upstream_status if isinstance(upstream_status, int) else None,
        )
        raise ApplicationError(503, "在线助手暂时无法生成回复，请重试") from None
    if approved_reply and on_text:
        on_text(text)
    return saved


def _fundus_release_record(result: dict) -> dict | None:
    if not result.get("approved_reply"):
        return None
    record = {
        "signal": result["research_status"],
        "score": result.pop("score"),
        "threshold": result.pop("threshold"),
        "job_id": result.pop("research_job_id"),
    }
    for key in ("task_version", "release_id", "release_fingerprint"):
        if key in result:
            record[key] = result.pop(key)
    return record


def _fundus_item_text(label: str, result: dict) -> str:
    if result.get("approved_reply"):
        return result["approved_reply"]
    reason = result.get("research_reason") or {
        "retry": "本次未能完成评分，可以重试。",
    }.get(result.get("research_status"), "本次暂时无法提供患者评分。")
    return f"{label}。{reason}"


def _fundus_checks(findings: dict) -> dict:
    if "fundus_checks" in findings:
        return findings["fundus_checks"]
    # Pending turns saved by earlier builds can still be resumed.
    checks = {}
    if findings.get("research_job_id") or findings.get("patient_view_status"):
        checks[RETINOPATHY_TASK] = {
            "job_id": findings.get("research_job_id"),
            "view_status": findings.get("patient_view_status"),
            "release_fingerprint": findings.get("patient_release_fingerprint"),
        }
    if findings.get("glaucoma_view_status"):
        checks[glaucoma.TASK] = {
            "job_id": findings.get("glaucoma_job_id"),
            "view_status": findings.get("glaucoma_view_status"),
            "release_fingerprint": findings.get("glaucoma_release_fingerprint"),
            "region": "视盘",
        }
    return checks


def _finish_fundus(check: dict, payload: MessageRequest, tools: TurnTools, run_id: str | None,
                   progress: Callable[[str], None] | None, *, deadline: float,
                   vision_model: str | None = None,
                   check_cancel: Callable[[], None] | None = None) -> dict:
    job_id = check.get("job_id")
    view_status = check.get("view_status")
    release_fingerprint = check.get("release_fingerprint")
    region = check.get("region") or "本次检查需要的眼底区域"
    if view_status == "missing":
        return {"research_status": "ungradable", "research_reason": f"照片未清楚显示{region}"}
    if view_status == "uncertain":
        return {"research_status": "ungradable", "research_reason": f"无法确认{region}是否清晰可见"}
    if not job_id:
        return {"research_status": "unavailable"}

    def keep_waiting() -> None:
        if check_cancel:
            check_cancel()
        if not repository.renew_turn(tools.session_id, payload.client_message_id):
            raise TurnCancelled()

    return wait_for_research(tools.user_id, tools.session_id, payload.attachment_ids[0], job_id,
                             progress=progress, keep_waiting=keep_waiting, release_fingerprint=release_fingerprint,
                             deadline=deadline, vision_model=vision_model)


def _step_recorder(run_id: str) -> Callable[[str, dict, Any], None]:
    """把成功的工具调用记成步骤；只存摘要，不复制患者原文。"""
    def record(name: str, args: dict, output: Any) -> None:
        raw = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        repository.record_step(run_id, f"tool:{name}:{digest}", "tool", digest,
                               _step_summary(name, output))
    return record


def _step_summary(name: str, output: Any) -> dict[str, Any]:
    text = getattr(output, "content", output)
    try:
        data = json.loads(text) if isinstance(text, str) else text
    except (TypeError, ValueError):
        return {"chars": len(str(text))}
    if name in {"read", "read_image"} and isinstance(data, dict):
        return {key: data[key] for key in ("offset", "total_chars", "truncated", "next_offset",
                                           "attachment_id", "page", "focus_hash", "readable")
                if key in data}
    if isinstance(data, list):
        return {"count": len(data)}
    if isinstance(data, dict):
        return data
    return {"chars": len(str(data))}


def _run_context(run: dict, steps: list[dict], partial: str = "") -> dict[str, Any]:
    """恢复时交给模型的结构化任务状态，不含患者原文。"""
    state = run.get("state") or {}
    context: dict[str, Any] = {
        "flow": run["flow"],
        "status": run["status"],
        "completed_steps": [step["step_key"] for step in steps],
    }
    question = state.get("pending_question")
    if isinstance(question, str) and question:
        context["pending_question"] = question[:500]
    if steps:
        context["do_not_repeat"] = [step["step_key"] for step in steps]
    if partial:
        context["continue_from"] = partial
    return context


def _save_reply(session: dict, payload: MessageRequest, digest: str, text: str,
                attachments: list[dict], advice: bool, *, degraded: bool = False,
                run_id: str | None = None, patient_result: dict | None = None,
                additional_results: list[dict] | None = None, analysis_progress: str = "") -> dict[str, Any]:
    session_id = session["session_id"]
    delivered = advice and agent.is_advice(text)
    repository.remove_failed_attempt(session_id, payload.client_message_id)
    fallback = FUNDUS_SKILLS[payload.skill][0] if payload.skill in FUNDUS_SKILLS else (
        "OCR 识别" if payload.skill == "ocr" else "发送了一份资料"
    )
    submitted = repository.add_message(
        session_id, role="user", kind="input",
        text=payload.text or fallback,
        meta={"input": payload.model_dump(exclude_defaults=True), "attachment_ids": payload.attachment_ids},
        client_message_id=payload.client_message_id,
        request_hash=digest, quote_message_id=payload.quote_message_id,
        corrects_message_id=payload.corrects_message_id,
    )
    meta: dict[str, Any] = {"source": "model_advice" if delivered else "model_chat",
                            "disclosure": AI_DISCLOSURE}
    if degraded:
        # 有只读工具不可用：回答照常保存，但摘要/导出与前端都能看到"资料不全"。
        meta["degraded"] = True
    if payload.skill:
        meta["attachment_skill"] = payload.skill
    if analysis_progress:
        meta["analysis_progress"] = analysis_progress
    if patient_result:
        meta["fundus_result"] = patient_result
    if additional_results:
        retinopathy = [{"task": RETINOPATHY_TASK, **patient_result}] if patient_result else []
        meta["fundus_results"] = [*retinopathy, *additional_results]
    if delivered:
        meta["template"] = "advice_v1"
    elif advice:
        # 模型判断信息还不够：下一条用户消息自动续接建议流程。
        meta["advice_pending"] = True
    assistant = repository.add_message(
        session_id, role="assistant", kind="advice" if delivered else "conversation",
        text=text, reply_to=submitted["id"], meta=meta,
    )
    if run_id:
        if delivered:
            repository.finish_run(session_id, payload.client_message_id, "done")
        elif advice:
            # 模型把关键问题问出来了：下一条消息续接同一流程，问题留给恢复时读。
            repository.finish_run(session_id, payload.client_message_id, "waiting_user",
                                  {"pending_question": text})
        else:
            repository.finish_run(session_id, payload.client_message_id, "done")
    if session.get("conversation_id"):
        for message in (submitted, assistant):
            progress = message["meta"].get("analysis_progress")
            conversations.append_message(session["user_id"], session["conversation_id"],
                                         message["role"], message["text"],
                                         meta={"analysis_progress": progress} if progress else None)
    result = {
        "session": repository.get_session(session_id), "session_id": session_id,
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
        if status == "cancelling" and not signal_cancel(session_id, client_message_id):
            # 本进程没有这一轮的运行线程：把轮次和恢复入口一起收尾。
            status = repository.force_cancel_turn(session_id, client_message_id)
            run = repository.get_run(session_id, client_message_id)
            if run:
                repository.finish_run(session_id, client_message_id, "cancelled", run["state"])
    return {"session_id": session_id, "client_message_id": client_message_id,
            "status": status, "cancelled": status in {"cancelling", "cancelled"}}


async def cancel_turn(session_id: str, client_message_id: str, user: User) -> dict[str, Any]:
    return await run_in_threadpool(_cancel_turn, session_id, client_message_id, user)


def upload(session_id: str, uploads: list[UploadFile], user: User) -> dict:
    _ensure_writable(_authorize(session_id, user))
    if not 1 <= len(uploads) <= 10:
        raise ApplicationError(422, "每次可选择 1 至 10 个文件")
    validated = []
    remaining = 25 * 1024 * 1024
    for item in uploads:
        name = formats.clean_name(item.filename or "")
        label = name or f"第 {len(validated) + 1} 个文件"
        data = item.file.read(min(files.MAX_BYTES, remaining) + 1)
        remaining -= len(data)
        if len(data) > files.MAX_BYTES or remaining < 0:
            raise ApplicationError(413, f"{label}：单个文件最多 10 MiB，每次合计最多 25 MiB")
        try:
            pages = files.validate_chat_file(name, data)
        except ApplicationError as error:
            raise ApplicationError(error.status_code, f"{label}：{error.detail}") from None
        validated.append((name, data, pages))

    identity = files.Identity(user_id=user["id"], guest_hash=None)
    uploaded_ids = []
    with db.transaction():
        _ensure_writable(_authorize(session_id, user))
        for name, data, pages in validated:
            uploaded_ids.append(files.store_attachment(identity, session_id, name, data, pages).attachment_id)
        return {"attachments": list_session_attachments(session_id, owner_user_id=user["id"]),
                "uploaded_attachment_ids": uploaded_ids}
