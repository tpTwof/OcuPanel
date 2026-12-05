"""Run paired synthetic cases through the chat service and its NDJSON producer."""

import io
import json
import logging
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from fastapi import UploadFile
from langsmith import tracing_context
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core import config, db
from database import init_db
from modules.chat import service, streaming
from modules.chat import tool_guard
from modules.chat.llm import LLMClient
from modules.chat.schemas import MessageRequest, SessionRequest
from modules.chat.tools import TurnTools
from modules.knowledge import service as knowledge
from modules.knowledge import patient_evidence
from modules.user.repository import create_user

from .trace import TurnTrace, elapsed


class MeasuredClient(LLMClient):
    def __init__(self, trace, arm):
        # Retries hide billable attempts from LangChain callbacks. Use one attempt for both arms.
        super().__init__(model=arm["model"], max_retries=0)
        self.trace = trace
        self.stream_usage = arm["stream_usage"]

    def _build_client(self):
        model = super()._build_client()
        options = {"callbacks": [self.trace]}
        if self.stream_usage:
            options["stream_usage"] = True
        return model.model_copy(update=options)

    def stream_reply(self, messages, *, system, tools=(), on_text=None, middleware=()):
        observed = [tool.model_copy(update={"callbacks": [self.trace]}) for tool in tools]
        return super().stream_reply(messages, system=system, tools=observed, on_text=on_text,
                                    middleware=middleware)


class MeasuredTools(TurnTools):
    # Skills run before the Agent and do not emit LangChain tool callbacks.
    def inspect_image(self, attachment_id, **options):
        return self._measure("inspect_image", super().inspect_image, attachment_id, **options)

    def ocr(self, attachment_id, page=1):
        return self._measure("ocr", super().ocr, attachment_id, page)

    def _measure(self, name, execute, *args, **options):
        trace = self.client.trace
        call_id = uuid4()
        trace.on_tool_start({}, "", run_id=call_id, name=name)
        try:
            result = execute(*args, **options)
        except Exception as error:
            trace.on_tool_error(error, run_id=call_id)
            raise
        trace.finish_tool(call_id, result)
        return result


class RetrievalEvents(logging.Handler):
    def __init__(self):
        super().__init__()
        self.events = []

    def emit(self, record):
        message = record.getMessage()
        if message.startswith(("patient_query_evidence ", "patient_education_search ", "patient_education_fallback ",
                               "patient_education_retrieval_failed ", "patient_education_index_ready ")):
            self.events.append(message)


class GuardEvents(logging.Handler):
    def __init__(self):
        super().__init__()
        self.events = []

    def emit(self, record):
        if record.msg.startswith("tool_call tool=%s outcome=%s "):
            tool, outcome, attempts, repairs, duration_ms, error_class = record.args
            self.events.append({"tool": tool, "outcome": outcome, "attempts": attempts,
                                "repairs": repairs, "duration_ms": duration_ms, "error_class": error_class})


def attachment_bytes(attachment):
    if not attachment["name"].endswith(".png"):
        return attachment["text"].encode("utf-8")
    image = Image.new("RGB", (480, 260), "white")
    drawing = ImageDraw.Draw(image)
    if attachment.get("shapes"):
        drawing.rectangle((35, 45, 175, 210), fill="navy")
        drawing.polygon([(240, 45), (205, 210), (420, 210)], fill="limegreen")
    else:
        drawing.multiline_text((30, 25), attachment["text"], font=ImageFont.load_default(size=30),
                               fill="black", spacing=12)
    with io.BytesIO() as buffer:
        image.save(buffer, format="PNG")
        return buffer.getvalue()


def check_tools(expected, forbidden, calls, models):
    issues = []
    requested = {name for call in models for name in call.get("requested_tools", [])}
    seen = {call["name"] for call in calls}
    for name in sorted((requested | seen).intersection(forbidden)):
        issues.append(f"forbidden_tool:{name}")
    for name, rule in expected.items():
        attempts = [call for call in calls if call["name"] == name]
        usable = [call for call in attempts if call["status"] == rule.get("status", "ok")]
        if not attempts:
            issues.append(f"{'tool_not_executed' if name in requested else 'tool_not_selected'}:{name}")
        elif rule.get("status") == "empty" and len(usable) < len(attempts):
            issue = "unexpected_nonempty_result" if any(call["status"] == "ok" for call in attempts) else "tool_status_mismatch"
            issues.append(f"{issue}:{name}")
        elif not usable:
            issues.append(f"tool_status_mismatch:{name}")
        elif "any_ids" in rule:
            results = [call["result"] for call in usable]
            evidence = [hit for result in results
                        for hit in (result.get("evidence", []) if isinstance(result, dict) else result)]
            ids = {hit.get("id") for hit in evidence if isinstance(hit, dict)}
            if not ids.intersection(rule["any_ids"]):
                issues.append(f"retrieval_miss:{name}")
        if usable and "fields" in rule and not any(
            isinstance(call["result"], dict)
            and all(call["result"].get(key) == value for key, value in rule["fields"].items())
            for call in usable
        ):
            issues.append(f"tool_result_mismatch:{name}")
    return issues


async def run_turn(case_turn, number, session_id, user, attachment_id, arm, retrieval, guard):
    payload = MessageRequest(client_message_id=f"turn-{number}", text=case_turn["text"],
                             want_advice=case_turn.get("want_advice", False), skill=case_turn.get("skill"),
                             attachment_ids=[attachment_id] if case_turn.get("attach") else [])
    trace = TurnTrace()
    pieces = []
    first_delta_ms = None
    assistant = None
    error_status = None
    retrieval.events.clear()
    guard.events.clear()

    async def submit(on_text, _on_progress):
        return await service.submit_message(session_id, payload, user, on_text=on_text)

    with patch.object(service, "platform_client", lambda: MeasuredClient(trace, arm)):
        started = perf_counter()
        async for line in streaming.message_events(submit):
            event = json.loads(line)
            if event["type"] == "delta":
                if first_delta_ms is None and event["text"].strip():
                    first_delta_ms = elapsed(started)
                pieces.append(event["text"])
            elif event["type"] == "done":
                assistant = event["data"]["assistant_message"]
            elif event["type"] == "error":
                error_status = event["status"]
        total_ms = elapsed(started)

    text = "".join(pieces)
    models, tools = trace.model_calls(), trace.tool_calls()
    issues = check_tools(case_turn.get("tools", {}), case_turn.get("forbid_tools", []), tools, models)
    actual = None
    if assistant:
        actual = "pending" if assistant["meta"].get("advice_pending") else assistant["kind"]
        if actual != case_turn["expect"]:
            issues.append("reply_kind_mismatch")
        if not text.strip() or text != assistant["text"]:
            issues.append("stream_contract")
        if not assistant["meta"].get("disclosure"):
            issues.append("missing_ai_disclosure")
    else:
        issues.append("model_error" if any(call["status"] == "error" for call in models)
                      else "generation_error")
    for event in retrieval.events:
        if event.startswith("patient_education_retrieval_failed"):
            issues.append("retrieval_error")
    return {"number": number, "text": text, "actual": actual, "error_status": error_status,
            "first_delta_ms": first_delta_ms, "total_ms": total_ms, "models": models,
            "tools": tools, "retrieval": list(retrieval.events), "guard": list(guard.events),
            "degraded": bool(assistant and assistant["meta"].get("degraded")), "issues": sorted(set(issues))}


async def run_case(case, repeat, arm, user, retrieval, guard):
    session_id = service.create(SessionRequest(title=case["id"]), user)["session"]["session_id"]
    attachment_id = None
    if attachment := case.get("attachment"):
        with io.BytesIO(attachment_bytes(attachment)) as data:
            result = service.upload(session_id, [UploadFile(data, filename=attachment["name"])], user)
        attachment_id = result["attachments"][0]["attachment_id"]
    turns = []
    with patch.object(config, "RAG_PATIENT_HYBRID_ENABLED", arm["rag"] == "hybrid"):
        for number, turn in enumerate(case["turns"], start=1):
            result = await run_turn(turn, number, session_id, user, attachment_id, arm, retrieval, guard)
            turns.append(result)
            if result["actual"] is None:  # A scripted follow-up cannot run against a missing reply.
                break
    return {"arm": arm["name"], "case_id": case["id"], "repeat": repeat, "turns": turns}


async def run(cases, arms, repeats):
    retrieval = RetrievalEvents()
    guard = GuardEvents()
    rows = []
    with TemporaryDirectory(prefix="ocupanel-chat-eval-") as folder, ExitStack() as stack:
        stack.enter_context(patch.object(db, "DB_PATH", Path(folder) / "eval.db"))
        stack.enter_context(patch.object(config, "FUNDUS_RESEARCH_ASSETS", ""))
        stack.enter_context(patch.object(config, "RAG_ENABLED", True))
        stack.enter_context(patch.object(config, "RAG_PATIENT_HYBRID_ENABLED",
                                         any(arm["rag"] == "hybrid" for arm in arms)))
        stack.enter_context(tracing_context(enabled=False))
        stack.enter_context(patch.object(service, "TurnTools", MeasuredTools))
        for logger, handler in ((knowledge.logger, retrieval), (patient_evidence.logger, retrieval),
                                (tool_guard.logger, guard)):
            stack.callback(logger.setLevel, logger.level)
            logger.setLevel(logging.INFO)
            logger.addHandler(handler)
            stack.callback(logger.removeHandler, handler)
        config.apply_hf_endpoint()
        init_db()
        user = create_user("evaluation", uuid4().hex, "合成测评账号")
        knowledge.retrieve_patient_education("干眼症状")  # Warm the shared BM25 index outside measured turns.
        async with knowledge.patient_education_lifespan() as hybrid_warmup:
            if hybrid_warmup is not None:
                await hybrid_warmup
            warmup = list(retrieval.events)
            for repeat in range(1, repeats + 1):
                for index, case in enumerate(cases):
                    order = arms if (repeat + index) % 2 else list(reversed(arms))
                    for arm in order:
                        rows.append(await run_case(case, repeat, arm, user, retrieval, guard))
    return rows, warmup
