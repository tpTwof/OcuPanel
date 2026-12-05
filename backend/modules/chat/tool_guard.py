"""工具参数修正、分级重试与降级。

三件事集中在这里：

- **参数修正**：模型输出的参数先做语法修复（代码围栏、尾逗号、单引号、全角标点），
  再按工具的参数模型做值归一（单位、眼别、日期、页码、附件白名单）。只修形式，
  不猜事实：数值、日期、眼别缺了就报错回给模型重出，绝不填默认值。
- **分级重试**：只读工具遇到超时/5xx/429 退避重试一次；确定性错误不重试；同一工具
  连续失败两次后熔断，本轮不再调用。
- **降级**：只读工具不可用时返回"用已有信息回答"的错误消息并标记 `degraded`；
  不允许继续用编造的数据作答。

所有失败只记工具名、字段名、次数和耗时，不记参数值或患者原文。
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from collections.abc import Callable
from typing import Any, Literal, Sequence, get_args, get_origin

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel, ValidationError

from core import config
from core.exceptions import ApplicationError
from modules.chat.cancellation import TurnCancelled

logger = logging.getLogger(__name__)

READ_ONLY = frozenset({"search_education", "read", "read_image", "compare_readings"})
SAFETY_CRITICAL = frozenset({"ocr", "inspect_image"})
MAX_TOOL_FAILURES = 2

_PASS_THROUGH_STATUS = frozenset({404, 413, 415, 422})
_TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})
_TRANSIENT_NAMES = frozenset({
    "TimeoutError", "ReadTimeout", "ConnectTimeout", "WriteTimeout", "PoolTimeout",
    "ConnectError", "ReadError", "RemoteProtocolError", "TransportError",
    "APITimeoutError", "APIConnectionError", "HTTPStatusError",
})
_TRANSIENT_HINT = "该资料源暂时不可用"
_BREAKER_TEXT = "{name} 本轮已多次失败，已停用。不要再调用它；用已有信息回答，并说明这项资料暂未获取到。"
_DEGRADED_TEXT = "{name} 本轮暂不可用（{reason}）。不要重复调用它；用已有信息回答，并说明这项资料暂未获取到。"
_TOOL_PROGRESS = {
    "search_education": "正在检索眼健康科普资料。",
    "read": "正在读取上传资料。",
    "read_image": "正在查看上传图片。",
    "compare_readings": "正在比较本轮提供的检查数值。",
}
_DEGRADED_PROGRESS = "部分资料暂不可用，将基于已有信息回答。"


class ToolAbort(RuntimeError):
    """工具失败不允许降级（安全关键或写侧），整轮终止。"""


class ArgumentProblem(Exception):
    """参数无法修正：带上字段、期望格式和一句提示，交给模型重出。"""

    def __init__(self, field_name: str | None, expected: str, hint: str) -> None:
        super().__init__(expected)
        self.field_name = field_name
        self.expected = expected
        self.hint = hint


@dataclass
class TurnPolicy:
    """一轮生成内跨工具共享的状态。"""

    document_ids: frozenset[str] = frozenset()
    image_ids: frozenset[str] = frozenset()
    degraded: bool = False
    aborted: str | None = None
    failures: dict[str, int] = field(default_factory=dict)
    # 步骤存档回调 (工具名, 参数, 结果)；失败只记日志，不影响回答。
    on_step: Callable[[str, dict[str, Any], Any], None] | None = None
    on_progress: Callable[[str], None] | None = None
    # 停止检查点：每次工具调用前调用，收到停止信号会抛 TurnCancelled。
    check_cancel: Callable[[], None] | None = None


def is_transient(exc: BaseException) -> bool:
    """瞬时故障：可以重试；确定性错误不在其中。"""
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, ApplicationError):
        return exc.status_code in _TRANSIENT_STATUS
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        return status == 429 or status >= 500
    return type(exc).__name__ in _TRANSIENT_NAMES


class ToolGuardMiddleware(AgentMiddleware):
    """在工具执行前修参数，执行失败时按分级策略处置。"""

    def __init__(self, policy: TurnPolicy | None = None, tools: Sequence[BaseTool] = ()) -> None:
        super().__init__()
        self.policy = policy or TurnPolicy()
        self._tools = {tool.name: tool for tool in tools}

    def wrap_tool_call(self, request: ToolCallRequest, handler):
        call = dict(request.tool_call)
        name = str(call.get("name", ""))
        call_id = str(call.get("id", ""))

        def execute(args: dict[str, Any]):
            return handler(request.override(tool_call={**call, "args": args}))

        return self.run(name, call.get("args"), call_id, execute)

    def run(self, name: str, raw_args: Any, call_id: str, execute) -> Any:
        if self.policy.check_cancel:
            self.policy.check_cancel()
        tool = self._tools.get(name)
        if tool is None:
            return self._message(name, call_id, f"{name} 不是可用工具，本轮不要调用它。")
        started = time.monotonic()
        if self.policy.failures.get(name, 0) >= MAX_TOOL_FAILURES:
            self.policy.degraded = True
            self._log(name, "degraded", 0, started, 0)
            self._report_progress(_DEGRADED_PROGRESS)
            return self._message(name, call_id, _BREAKER_TEXT.format(name=name))

        try:
            args, repairs = repair_arguments(tool, raw_args)
        except ArgumentProblem as problem:
            self._fail(name)
            self._log(name, "denied", 0, started, 0)
            return self._message(name, call_id, _problem_text(name, problem))

        attachment_ids = {"read": self.policy.document_ids, "read_image": self.policy.image_ids}
        if name in attachment_ids and args.get("attachment_id") not in attachment_ids[name]:
            self._fail(name)
            self.policy.degraded = True
            self._log(name, "denied", 0, started, 0)
            # 与工具自己的返回保持同一种形状，模型不需要区分两种"读不到"。
            return self._message(name, call_id, json.dumps({"error": "附件不存在"}, ensure_ascii=False))

        if stage := _TOOL_PROGRESS.get(name):
            self._report_progress(stage)
        attempts = 0
        while True:
            if self.policy.check_cancel:
                self.policy.check_cancel()
            attempts += 1
            try:
                result = execute(args)
            except (ToolAbort, TurnCancelled):
                raise
            except Exception as exc:  # noqa: BLE001 - 统一按分级策略处置
                if name in READ_ONLY and is_transient(exc) and attempts == 1:
                    self._log(name, "retrying", attempts, started, len(repairs))
                    self._report_progress("正在重试获取资料。")
                    time.sleep(config.CHAT_RETRY_BACKOFF_SECONDS)
                    continue
                if name in READ_ONLY:
                    self._fail(name)
                    self.policy.degraded = True
                    outcome = "retried" if attempts > 1 else "degraded"
                    self._log(name, outcome, attempts, started, len(repairs), type(exc).__name__)
                    self._report_progress(_DEGRADED_PROGRESS)
                    return self._message(name, call_id, _DEGRADED_TEXT.format(
                        name=name, reason=_TRANSIENT_HINT))
                self.policy.aborted = name
                self._log(name, "aborted", attempts, started, len(repairs), type(exc).__name__)
                raise ToolAbort(f"{name} 失败，且不允许降级") from exc
            self._log(name, "repaired" if repairs else "ok", attempts, started, len(repairs))
            if self.policy.on_step is not None:
                try:
                    self.policy.on_step(name, args, result)
                except Exception:  # noqa: BLE001 - 记账失败不能让整轮回答失败
                    logger.warning("tool_step_record_failed tool=%s", name)
            return result

    def _report_progress(self, stage: str) -> None:
        if self.policy.on_progress:
            try:
                self.policy.on_progress(stage)
            except Exception as error:
                logger.warning("tool_progress_failed error_type=%s", type(error).__name__)

    def _fail(self, name: str) -> None:
        self.policy.failures[name] = self.policy.failures.get(name, 0) + 1

    @staticmethod
    def _message(name: str, call_id: str, text: str) -> ToolMessage:
        return ToolMessage(content=text, name=name, tool_call_id=call_id, status="error")

    @staticmethod
    def _log(name: str, outcome: str, attempts: int, started: float, repairs: int,
             error_class: str = "") -> None:
        logger.info(
            "tool_call tool=%s outcome=%s attempts=%s repairs=%s duration_ms=%s error_class=%s",
            name, outcome, attempts, repairs, int((time.monotonic() - started) * 1000),
            error_class or "-",
        )


def _problem_text(name: str, problem: ArgumentProblem) -> str:
    field_name = problem.field_name or "参数"
    return (
        f"{name} 的参数不符合要求：{field_name} 期望 {problem.expected}。{problem.hint} "
        "请重新生成工具调用，只输出一个 JSON 对象，不要代码围栏或解释。"
    )


# ---------------------------------------------------------------------------
# 参数修正
# ---------------------------------------------------------------------------

_EYE_ALIASES = {
    "right": "right", "r": "right", "od": "right", "re": "right", "右": "right", "右眼": "right",
    "left": "left", "l": "left", "os": "left", "le": "left", "左": "left", "左眼": "left",
}
_UNIT_ALIASES = {
    "mmhg": "mmHg", "毫米汞柱": "mmHg", "mm hg": "mmHg",
    "kpa": "kPa", "千帕": "kPa",
}
_FULL_WIDTH = str.maketrans({
    "｛": "{", "｝": "}", "［": "[", "］": "]", "：": ":", "，": ",",
    "“": '"', "”": '"', "‘": "'", "’": "'",
})


def repair_arguments(tool: BaseTool, raw: Any) -> tuple[dict[str, Any], list[str]]:
    """把模型给的参数修成工具参数模型能接受的形式。返回 (参数, 修正动作)。"""
    actions: list[str] = []
    data = _parse_object(raw, actions)
    schema = getattr(tool, "args_schema", None)
    if schema is None:
        return data, actions
    repaired = _coerce_model(schema, data, "", actions)
    try:
        validated = schema.model_validate(repaired)
    except ValidationError as exc:
        first = exc.errors()[0]
        path = ".".join(str(part) for part in first["loc"]) or None
        raise ArgumentProblem(path, first["msg"], "请按工具参数格式重出参数。") from None
    return validated.model_dump(), actions


def _parse_object(raw: Any, actions: list[str]) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if raw is None:
        raise ArgumentProblem(None, "JSON 对象", "缺少工具参数。")
    text = str(raw).strip()
    stripped = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
    stripped = re.sub(r"\s*```$", "", stripped)
    if stripped != text:
        actions.append("fence")
        text = stripped
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ArgumentProblem(None, "JSON 对象", "参数不是 JSON 对象。")
    original = text[start:end + 1]
    body = original.translate(_FULL_WIDTH)
    body = re.sub(r",\s*([}\]])", r"\1", body)
    body = re.sub(r"\bTrue\b", "true", body)
    body = re.sub(r"\bFalse\b", "false", body)
    body = re.sub(r"\bNone\b", "null", body)
    if body != original:
        actions.append("syntax")
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        try:
            parsed = json.loads(body.replace("'", '"'))
        except json.JSONDecodeError:
            raise ArgumentProblem(None, "合法 JSON", "参数不是合法 JSON。") from None
        actions.append("quotes")
    if not isinstance(parsed, dict):
        raise ArgumentProblem(None, "JSON 对象", "参数必须是对象。")
    return parsed


def _coerce_model(model: type[BaseModel], data: Any, prefix: str, actions: list[str]) -> dict[str, Any]:
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            raise ArgumentProblem(prefix or None, "JSON 对象", "嵌套参数不是合法 JSON。") from None
    if not isinstance(data, dict):
        raise ArgumentProblem(prefix or None, "JSON 对象", "参数必须是对象。")
    fields = model.model_fields
    result: dict[str, Any] = {}
    for key, value in data.items():
        path = f"{prefix}{key}"
        if key not in fields:
            actions.append(f"drop:{path}")
            continue
        result[key] = _coerce_value(fields[key].annotation, value, path, actions)
    for key, info in fields.items():
        if key not in result and info.is_required():
            raise ArgumentProblem(f"{prefix}{key}", _describe(info.annotation), "缺少必填参数。")
        if key in result and info.is_required() and result[key] in ("", None):
            raise ArgumentProblem(f"{prefix}{key}", _describe(info.annotation), "必填参数不能为空。")
    return result


def _coerce_value(annotation: Any, value: Any, path: str, actions: list[str]) -> Any:
    if value is None:
        return None
    origin = get_origin(annotation)
    if origin is Literal:
        return _coerce_literal(value, get_args(annotation), path, actions)
    if origin in (list, set, tuple) or annotation in (list, set, tuple):
        items = value if isinstance(value, (list, tuple, set)) else [value]
        if not isinstance(value, (list, tuple, set)):
            actions.append(f"wrap:{path}")
        item_type = get_args(annotation)[0] if get_args(annotation) else Any
        return [_coerce_value(item_type, item, f"{path}[{index}]", actions)
                for index, item in enumerate(items)]
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _coerce_model(annotation, value, f"{path}.", actions)
    if annotation is str:
        text = str(value).strip()
        if text != value:
            actions.append(f"trim:{path}")
        return text
    if annotation is int:
        return _to_int(value, path, actions)
    if annotation is float:
        return _to_float(value, path, actions)
    if annotation is Decimal:
        return _to_decimal(value, path, actions)
    if annotation is date:
        return _to_date(value, path, actions)
    if annotation is bool:
        return _to_bool(value, path, actions)
    return value


def _coerce_literal(value: Any, allowed: tuple[Any, ...], path: str, actions: list[str]) -> Any:
    if value in allowed:
        return value
    text = str(value).strip()
    name = path.rsplit(".", 1)[-1].rsplit("[", 1)[0]
    aliases = _EYE_ALIASES if name == "eye" else _UNIT_ALIASES if name == "unit" else {}
    mapped = aliases.get(text.casefold()) or aliases.get(text)
    if mapped in allowed:
        actions.append(f"alias:{path}")
        return mapped
    folded = {str(item).casefold(): item for item in allowed}
    if text.casefold() in folded:
        actions.append(f"case:{path}")
        return folded[text.casefold()]
    raise ArgumentProblem(path, "、".join(str(item) for item in allowed), "只能取其中一项。")


def _to_int(value: Any, path: str, actions: list[str]) -> int:
    if isinstance(value, bool):
        raise ArgumentProblem(path, "整数", "不要用布尔值代替页码。")
    if isinstance(value, int):
        return value
    match = re.search(r"-?\d+", str(value))
    if not match:
        raise ArgumentProblem(path, "整数（如 2）", "只写数字。")
    number = Decimal(match.group())
    if number != number.to_integral_value():
        raise ArgumentProblem(path, "整数（如 2）", "只写整数。")
    if str(value).strip() != match.group():
        actions.append(f"int:{path}")
    return int(number)


def _to_float(value: Any, path: str, actions: list[str]) -> float:
    return float(_to_decimal(value, path, actions))


def _to_decimal(value: Any, path: str, actions: list[str]) -> Decimal:
    if isinstance(value, Decimal):
        return value
    text = str(value).strip().replace(" ", "").replace("，", ".")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        raise ArgumentProblem(path, "数字（如 18）", "只写数值，单位由 unit 字段表达。")
    if text != match.group():
        actions.append(f"decimal:{path}")
    try:
        return Decimal(match.group())
    except InvalidOperation:
        raise ArgumentProblem(path, "数字（如 18）", "数值无法解析。") from None


def _to_date(value: Any, path: str, actions: list[str]) -> date:
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if re.fullmatch(r"\d{8}", text):
        year, month, day = int(text[:4]), int(text[4:6]), int(text[6:])
        if 1900 <= year <= 2100:
            actions.append(f"date:{path}")
            return date(year, month, day)
    match = re.search(r"(\d{4})\D{0,3}(\d{1,2})\D{0,3}(\d{1,2})", text)
    if match:
        try:
            parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            raise ArgumentProblem(path, "日期（如 2024-01-05）", "日期不存在。") from None
        actions.append(f"date:{path}")
        return parsed
    raise ArgumentProblem(path, "日期（如 2024-01-05）", "日期格式不对。")


def _to_bool(value: Any, path: str, actions: list[str]) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if text in {"true", "1", "yes", "是"}:
        actions.append(f"bool:{path}")
        return True
    if text in {"false", "0", "no", "否"}:
        actions.append(f"bool:{path}")
        return False
    raise ArgumentProblem(path, "true 或 false", "布尔参数只接受 true/false。")


def _describe(annotation: Any) -> str:
    origin = get_origin(annotation)
    if origin is Literal:
        return "、".join(str(item) for item in get_args(annotation))
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return "对象"
    names = {str: "字符串", int: "整数", float: "小数", Decimal: "数值", date: "日期", bool: "布尔"}
    return names.get(annotation, "有效值")
