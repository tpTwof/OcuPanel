"""Evaluation-only callbacks for the real model and tools."""

import json
from threading import Lock
from time import perf_counter

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import ToolMessage


def elapsed(started):
    return round((perf_counter() - started) * 1000, 2)


class TurnTrace(BaseCallbackHandler):
    def __init__(self):
        self.lock = Lock()
        self.models = {}
        self.tools = {}

    def _start(self, calls, run_id, name, **details):
        with self.lock:
            calls[run_id] = {"name": name, "status": "incomplete", "started": perf_counter(), **details}

    def _end(self, calls, run_id, **result):
        with self.lock:
            call = calls[run_id]
            call.update(ms=elapsed(call.pop("started")), **result)

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self._start(self.models, run_id, "model")

    def on_llm_end(self, response, *, run_id, **kwargs):
        messages = [generation.message for batch in response.generations for generation in batch]
        usage = getattr(messages[0], "usage_metadata", None) if len(messages) == 1 else None
        tokens = None
        if usage and all(type(usage.get(key)) is int and usage[key] >= 0
                         for key in ("input_tokens", "output_tokens")):
            tokens = {key: usage[key] for key in ("input_tokens", "output_tokens")}
        # Retain requested tool names so an unknown/unexecuted tool differs from no selection.
        requested = [call.get("name") for message in messages
                     for field in ("tool_calls", "invalid_tool_calls")
                     for call in getattr(message, field, [])]
        self._end(self.models, run_id, status="ok", tokens=tokens, requested_tools=requested)

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._end(self.models, run_id, status="error", error=type(error).__name__,
                  status_code=getattr(error, "status_code", None), tokens=None)

    def on_tool_start(self, serialized, input_str, *, run_id, name=None, inputs=None, **kwargs):
        arguments = json.loads(json.dumps(inputs, ensure_ascii=False, default=str)) if inputs is not None else None
        self._start(self.tools, run_id, name or (serialized or {}).get("name"), arguments=arguments)

    def on_tool_end(self, output, *, run_id, **kwargs):
        failed = isinstance(output, ToolMessage) and output.status == "error"
        value = output.content if isinstance(output, ToolMessage) else output
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        self.finish_tool(run_id, value, failed=failed)

    def on_tool_error(self, error, *, run_id, **kwargs):
        self._end(self.tools, run_id, status="error", error=type(error).__name__)

    def finish_tool(self, run_id, value, *, failed=False):
        if failed or (isinstance(value, dict) and "error" in value):
            status = "error"
        elif not value or (isinstance(value, dict) and (
            value.get("readable") is False
            or ("evidence" in value and not value["evidence"] and value.get("status") == "no_match")
        )):
            status = "empty"
        else:
            status = "ok"
        self._end(self.tools, run_id, status=status, result=value)

    def model_calls(self):
        return self._public(self.models)

    def tool_calls(self):
        return self._public(self.tools)

    def _public(self, calls):
        with self.lock:
            return [{key: value for key, value in call.items() if key != "started"}
                    for call in calls.values()]
