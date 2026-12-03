"""平台模型接入：构造 LangChain 模型、发起调用、把故障翻成可读文案。

回复是纯文本：`stream_reply` 边写边把片段交给调用方，拼接结果就是保存的正文。

边界：

- **凭据只在服务端**：平台密钥由 `core/config.py` 从环境变量读取，患者不需要、也不
  能自带 API Key；
- **模型自己决定怎么说**：要不要追问、信息够不够、建议怎么写，都由模型按提示词判断；
  工具只返回数据，代码不解析回复内容；
- **未配置即不可用**：`platform_client()` 在没配模型时返回 `None`，调用方必须报错，
  不允许把"模型没配好"伪装成"没有问题的结论"。

错误语义：模型不可用一律抛 `LLMUnavailable`（消息已由 `describe_llm_error` 转成可读
文案）。调用方要么把它翻成 HTTP 502 交给用户，要么显式降级到模板。

这一层原先放在 `core/llm/`，但只有 chat 一个消费者，因此按模块归属并进来。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Sequence

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage
from langgraph.constants import TAG_NOSTREAM

from core import config

logger = logging.getLogger(__name__)

# 工具参数不是合法 JSON 时（LangChain 会把这类调用放进 invalid_tool_calls），
# 重问一次时的纠正说明；不进入会话历史，也不落库。
JSON_CORRECTION = (
    "上一次的工具调用参数不是合法 JSON，已被丢弃。请重新输出一次工具调用："
    "参数必须是合法 JSON 对象，字段名和字符串用双引号，不要代码围栏或额外文字。"
)


class LLMUnavailable(RuntimeError):
    """模型端点不可用：鉴权失败、余额不足、超时、连接异常等。

    继承 RuntimeError 是为了兼容既有 `except RuntimeError` 的调用点；
    `str(exc)` 已经是 `describe_llm_error` 生成的可读文案。
    """


def resolve_model(model: str | None = None) -> str:
    """模型名：显式入参 > PLATFORM_LLM_MODEL（含 OPENAI_MODEL 别名） > 默认值。"""
    return model or config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL


def _resolve_base_url() -> str | None:
    """OpenAI 兼容端点。None 表示官方 OpenAI API。"""
    return config.PLATFORM_LLM_BASE_URL or None


def _thinking_options(base_url: str | None) -> dict[str, dict[str, str]] | None:
    """关闭推理（thinking）模式，单次调用可快 2-3 倍。

    项目走的是 OpenAI 兼容网关；若某厂商不认这个字段并报错，把 LLM_DISABLE_THINKING
    设为 0 即可。
    """
    return {"thinking": {"type": "disabled"}} if config.LLM_DISABLE_THINKING and base_url else None


def describe_llm_error(exc: BaseException, base_url: str | None = None) -> str:
    """把 SDK 抛出的嵌套异常压成一行可读信息，并附上排查提示。

    提示语指向运维配置（`backend/.env` 的 PLATFORM_LLM_*），因为患者端没有任何可以
    自己改的模型设置。
    """
    if isinstance(exc, LLMUnavailable):
        # 已经翻译过，再包一层会变成「LLMUnavailable: RuntimeError: ...」的套娃。
        return str(exc)
    chain = []
    cur = exc
    while cur is not None and len(chain) < 4:
        text = str(cur).strip()
        name = type(cur).__name__
        if text:
            chain.append(f"{name}: {text}")
        else:
            chain.append(name)
        cur = cur.__cause__ or cur.__context__

    detail = " | ".join(chain) if chain else type(exc).__name__
    joined = detail.lower()

    endpoint = base_url or _resolve_base_url()
    where = "backend/.env 中 PLATFORM_LLM_API_KEY 对应的"

    hints = []
    if "certificate_verify_failed" in joined or "self-signed certificate" in joined:
        hints.append(
            "TLS 证书校验失败：本机代理/杀软可能在做 HTTPS 中间人。"
            "可先关闭代理直连，或设置 SSL_CERT_FILE 指向代理根证书。"
        )
    if "connection error" in joined or "connect" in joined:
        hints.append(
            f"无法建立连接：确认接口地址 {endpoint} 可访问；"
            "若 shell 里残留 HTTPS_PROXY/HTTP_PROXY，请先清空（Remove-Item Env:HTTPS_PROXY）。"
        )
    if "401" in joined or "authentication" in joined or "invalid_api_key" in joined:
        hints.append(f"鉴权失败：检查{where} API Key 是否正确、是否已过期。")
    if "404" in joined or ("model" in joined and "not exist" in joined):
        hints.append(
            f"模型名或接口地址可能不对：当前模型在 {endpoint} 上不存在，"
            "核对「接口地址 + 模型」是否为同一家服务商。"
        )
    if "402" in joined or "insufficient balance" in joined:
        hints.append("账户余额不足，请到服务商控制台充值。")

    if hints:
        detail += "  → " + " ".join(hints)
    return detail


def redact(text: str) -> str:
    """日志里出现平台密钥时打码。"""
    key = config.PLATFORM_LLM_API_KEY
    return text.replace(key, "***") if key else text


def _normalize_text(message: Any) -> str:
    """把模型返回统一成纯文本。

    部分兼容网关把内容拆成 content 分片列表返回；这里保持一致的空值/分片处理，
    不把 list 直接抛给下游的 JSON 解析。
    """
    content = getattr(message, "content", message)
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    return (content or "").strip()


def _chunk_text(message: Any) -> str:
    """取出一个流式分片里的正文。

    与 `_normalize_text` 的区别：不 strip，逐 token 拼接时空格和换行要原样保留；
    工具调用分片的 content 是空串，自然被丢掉。
    """
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    return ""


def _to_messages(messages: Sequence[dict]) -> list[Any]:
    """把 `{"role", "content"}` 字典映射成 LangChain 消息对象。

    只保留 system / user / assistant 三种角色，空内容丢弃——与迁移前的行为一致。
    """
    mapping = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}
    return [
        mapping[item["role"]](content=item["content"])
        for item in messages
        if item.get("role") in mapping and item.get("content")
    ]


def _build_model(*, api_key: str | None, model: str | None = None,
                 base_url: str | None = None, max_retries: int | None = None) -> Any:
    """构造未绑定参数的 ChatOpenAI。

    每次调用新建客户端：key 与端点可能在会话中途被改，按调用重建最省心。
    温度、输出上限与思考开关由调用方 `bind(...)`，这样测试能直接观察到参数。
    """
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        api_key=api_key,
        base_url=base_url,
        model=resolve_model(model),
        timeout=config.LLM_TIMEOUT,
        max_retries=config.LLM_MAX_RETRIES if max_retries is None else max_retries,
    )


class LLMClient:
    """平台模型的唯一出口：构造客户端、发起调用、把故障翻成可读文案。

    这里是 LangChain 的适配层，不是替代品：模型、Agent 循环和流式输出都来自
    LangChain，只把 SDK 细节（参数、超时、异常类型）收在一处。业务侧只看到
    `stream_reply`、`vision` 和 `complete_with_metadata`。

    失败一律抛 `LLMUnavailable`，绝不返回"看起来正常"的空串。
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        *,
        max_retries: int | None = None,
    ) -> None:
        self.api_key = api_key or config.PLATFORM_LLM_API_KEY
        self.model = resolve_model(model)
        self.base_url = base_url if base_url is not None else _resolve_base_url()
        self.max_retries = max_retries

    def complete_with_metadata(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, AIMessage]:
        """与文本补全走同一调用路径，另返回供自检使用的消息元数据。"""
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        return self._invoke(
            messages, temperature=0.7 if temperature is None else temperature,
            max_tokens=max_tokens,
        )

    def stream_progress(self, fact: str, *, system: str, on_text: Callable[[str], None]) -> None:
        """Stream a short public update using only the supplied observation."""
        messages = _to_messages([{"role": "system", "content": system}, {"role": "user", "content": fact}])
        options = _thinking_options(self.base_url)
        try:
            for chunk in self._build_client().stream(messages, temperature=0.3, max_tokens=96,
                                                     timeout=5, extra_body=options):
                content = chunk.content
                if isinstance(content, str):
                    on_text(content)
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") == "text":
                            on_text(part.get("text", ""))
        except Exception as exc:
            raise LLMUnavailable(describe_llm_error(exc, self.base_url)) from exc

    def stream_reply(self, messages: list[dict], *, system: str, tools=(),
                     on_text: Callable[[str], None] | None = None,
                     middleware: Sequence[Any] = ()) -> str:
        """跑一轮 Agent，边写边把文字交给 `on_text`，返回完整正文。

        回复是纯文本，没有结构化动作；工具调用只用于取数据。`on_text` 收到的片段按
        顺序拼接就是返回值，也是保存下来的正文。

        `middleware` 用来接参数修正与分级重试；参数 JSON 不合法时模型调用会被
        LangChain 丢进 `invalid_tool_calls`，这里在流结束后识别并重问一次。
        """
        try:
            from langchain.agents import create_agent

            model = self._build_client().model_copy(update={
                "temperature": 0.3, "max_tokens": config.CHAT_OUTPUT_TOKENS,
                "extra_body": _thinking_options(self.base_url),
            })
            agent = create_agent(model, tools=list(tools), system_prompt=system,
                                 middleware=list(middleware))
            reply, usage, invalid = self._stream_agent(agent, messages, on_text)
            if not reply and invalid:
                correction = [*messages, {"role": "user", "content": JSON_CORRECTION}]
                reply, usage, invalid = self._stream_agent(agent, correction, on_text)
        except Exception as exc:
            raise LLMUnavailable(describe_llm_error(exc, self.base_url)) from exc
        if usage:
            logger.info(
                "chat_usage model=%s prompt_tokens=%s completion_tokens=%s cached_tokens=%s",
                self.model, usage["prompt"], usage["completion"], usage["cached"],
            )
        if not reply:
            raise LLMUnavailable("模型未返回可用文本。")
        return reply

    def _stream_agent(self, agent: Any, messages: list[dict],
                      on_text: Callable[[str], None] | None) -> tuple[str, dict[str, int], list[dict]]:
        """跑一次 Agent 流，只收集模型自己写的文字、用量和坏工具调用。"""
        pieces: list[str] = []
        usage: dict[str, int] = {}
        invalid: list[dict] = []
        for event in agent.stream({"messages": messages}, config={"recursion_limit": 12},
                                  stream_mode=["messages"], version="v2"):
            message = event["data"][0]
            # 只取模型自己写的文字：工具返回的内容也会出现在这条流里。
            if not isinstance(message, (AIMessage, AIMessageChunk)):
                continue
            invalid.extend(getattr(message, "invalid_tool_calls", None) or [])
            meta = getattr(message, "usage_metadata", None)
            if meta:
                # 分片里的用量通常是累计值，直接覆盖；真实计费以网关为准。
                details = meta.get("input_token_details") or {}
                usage = {
                    "prompt": int(meta.get("input_tokens") or 0),
                    "completion": int(meta.get("output_tokens") or 0),
                    "cached": int(details.get("cache_read") or 0),
                }
            text = _chunk_text(message)
            if text:
                pieces.append(text)
                if on_text:
                    on_text(text)
        return "".join(pieces).strip(), usage, invalid

    def vision(self, instructions: str, data_url: str) -> str:
        """把图片和指令交给视觉模型，返回文字。

        指令由调用方（工具层）提供：这里只负责组装消息、调用和错误翻译，
        不放任何领域提示词。
        """
        message = HumanMessage(content=[
            {"type": "text", "text": instructions},
            {"type": "image_url", "image_url": {"url": data_url}},
        ])
        try:
            # 视觉调用可能发生在 Agent 工具内，结果只交回工具。
            result = self._build_client().invoke([message], config={"tags": [TAG_NOSTREAM]})
            return _normalize_text(result)
        except Exception as exc:
            raise LLMUnavailable(describe_llm_error(exc, self.base_url)) from exc

    def _build_client(self):
        """每次调用新建 LangChain ChatOpenAI，避免共享连接状态。"""
        return _build_model(
            api_key=self.api_key, model=self.model, base_url=self.base_url,
            max_retries=self.max_retries,
        )

    def _invoke(self, messages: list[dict], *, temperature: float,
                max_tokens: int | None = None) -> tuple[str, AIMessage]:
        """统一的文本模型调用，保留响应元数据供平台自检使用。

        温度、输出上限与思考开关都在这里 bind，调用方不必各自记住这些参数。
        """
        options: dict = {"temperature": temperature}
        if max_tokens is not None:
            options["max_tokens"] = max_tokens
        extra = _thinking_options(self.base_url)
        if extra:
            options["extra_body"] = extra
        payload = _to_messages(messages)
        try:
            result = self._build_client().bind(**options).invoke(payload)
        except Exception as exc:  # noqa: BLE001 - 统一转成可读的 LLMUnavailable
            raise LLMUnavailable(describe_llm_error(exc, self.base_url)) from exc
        text = _normalize_text(result)
        if not text:
            raise LLMUnavailable("模型未返回可用文本。")
        return text, result


def platform_client(*, max_retries: int | None = None) -> LLMClient | None:
    """构造平台模型客户端；未配置时返回 None，调用方必须回退固定模板。"""
    if not config.PLATFORM_LLM_API_KEY:
        return None
    return LLMClient(
        api_key=config.PLATFORM_LLM_API_KEY,
        model=config.PLATFORM_LLM_MODEL,
        base_url=config.PLATFORM_LLM_BASE_URL,
        max_retries=max_retries,
    )
