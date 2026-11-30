"""通过生产环境的 LangChain 接入检查平台模型能力。"""

from __future__ import annotations

import sys
from time import perf_counter
from typing import TextIO


def mask(key: str | None) -> str:
    """在自检输出中显示已脱敏的凭据。"""
    if not key:
        return "(未设置)"
    return key[:6] + "***" + key[-4:] if len(key) > 12 else "***"


def check_platform_llm(out: TextIO | None = None) -> int:
    """用合成输入检查文本回复与工具调用，返回命令退出码。"""
    from core import config

    out = out or sys.stdout
    api_key = config.PLATFORM_LLM_API_KEY
    base_url = config.PLATFORM_LLM_BASE_URL or "https://api.openai.com (官方默认)"
    model_name = config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL
    if api_key:
        base_url = base_url.replace(api_key, "***")
        model_name = model_name.replace(api_key, "***")
    print("解释器   =", sys.executable, file=out)
    print("base_url =", base_url, file=out)
    print("model    =", model_name, file=out)
    print("api_key  =", mask(api_key), file=out)

    if not api_key:
        print("\n[FAIL] 未读到 PLATFORM_LLM_API_KEY，请检查 backend/.env", file=out)
        return 1

    try:
        from langchain_core.tools import tool

        from modules.chat.llm import LLMUnavailable, platform_client
    except ModuleNotFoundError as exc:
        print(f"\n[FAIL] 当前 Python 缺少依赖 {exc.name}，请用项目虚拟环境运行。", file=out)
        return 1

    client = platform_client(max_retries=0)
    if client is None:
        print("\n[FAIL] 平台模型凭据不可用。", file=out)
        return 1

    failed = False
    started = perf_counter()
    try:
        _, response = client.complete_with_metadata("Reply with exactly: ok", temperature=0, max_tokens=32)
    except LLMUnavailable as exc:
        print("\n[FAIL] 文本调用", str(exc).replace(api_key, "***"), file=out)
        failed = True
    else:
        print(f"\n[OK] 文本调用 ({perf_counter() - started:.2f}s)", file=out)
        model = response.response_metadata.get("model_name")
        print("  返回模型 =", str(model).replace(api_key, "***") if model else "未提供", file=out)
        usage = response.usage_metadata
        if usage:
            print(
                f"  用量     = prompt {usage['input_tokens']} / completion {usage['output_tokens']}"
                f" / total {usage['total_tokens']}", file=out,
            )
        else:
            print("  用量     = 未提供", file=out)

    started = perf_counter()
    called = {"echo": False}

    @tool
    def smoke_echo(text: str) -> str:
        """原样返回传入的文本。"""
        called["echo"] = True
        return f"smoke_test:{text}"

    try:
        reply = client.stream_reply(
            [{"role": "user", "content": "Synthetic check: call smoke_echo with text ok, then reply with its result."}],
            system="This is a capability check. Always call the smoke_echo tool before answering.",
            tools=[smoke_echo],
        )
        if not called["echo"] or "smoke_test" not in reply:
            raise LLMUnavailable("模型没有按自检要求调用工具。")
    except LLMUnavailable as exc:
        print("\n[FAIL] 工具调用", str(exc).replace(api_key, "***"), file=out)
        failed = True
    else:
        print(f"\n[OK] 工具调用 ({perf_counter() - started:.2f}s)", file=out)
    return int(failed)


def main() -> int:
    return check_platform_llm()


if __name__ == "__main__":
    sys.exit(main())
