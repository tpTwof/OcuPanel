"""平台模型自检与流式契约：两条调用路径都不依赖真实网络。"""

from __future__ import annotations

import asyncio
import io
import json
import os
import unittest
from contextlib import aclosing
from unittest.mock import patch

import httpx
from langchain_openai import ChatOpenAI
from support import config, offline_services

from common.utils import check_platform_llm
from modules.chat import llm
from modules.chat.streaming import message_events


def stream_body(chunks: list[dict], finish_reason: str | None = None) -> str:
    """把 delta 列表拼成 OpenAI 风格的 SSE 文本。"""
    events = []
    for delta in chunks:
        event = {"id": "check", "object": "chat.completion.chunk", "created": 0,
                 "model": "test-model", "choices": [
                     {"index": 0, "delta": delta, "finish_reason": None},
                 ]}
        events.append(f"data: {json.dumps(event, ensure_ascii=False)}\n\n")
    final = {"id": "check", "object": "chat.completion.chunk", "created": 0,
             "model": "test-model", "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}]}
    events.append(f"data: {json.dumps(final)}\n\n")
    return "".join(events) + "data: [DONE]\n\n"


class PlatformLLMTests(unittest.TestCase):
    api_key = "fake-platform-key-for-tests"

    def setUp(self):
        self.enterContext(offline_services())
        self.enterContext(patch.dict(os.environ, {
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
        }))

    def run_check(self, *, tool_works=True, usage=True, tool_times_out=False):
        payloads = []

        def respond(request):
            self.assertEqual(request.url.host, "configured.example")
            payload = json.loads(request.content)
            payloads.append(payload)
            if not payload.get("stream"):
                # 第一步：文本补全
                response = {
                    "id": "chatcmpl-check", "object": "chat.completion", "created": 0,
                    "model": "configured-model",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                                 "finish_reason": "stop"}],
                }
                if usage:
                    response["usage"] = {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}
                return httpx.Response(200, json=response)

            # 第二步：带工具的流式调用
            if not payload.get("tools"):
                return httpx.Response(400, json={"error": {"message": "tools disabled"}})
            if tool_times_out:
                raise httpx.ReadTimeout("timed out", request=request)
            if not tool_works:
                return httpx.Response(400, json={"error": {"message": f"tools disabled: {self.api_key}"}})
            name = payload["tools"][0]["function"]["name"]
            if payload["messages"][-1].get("role") == "tool":
                return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                      text=stream_body([{"role": "assistant", "content": "smoke_test:ok"}]))
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text=stream_body([
                                      {"role": "assistant", "content": None, "tool_calls": [{
                                          "index": 0, "type": "function", "id": "call_check",
                                          "function": {"name": name,
                                                       "arguments": '{"text": "ok"}'},
                                      }]},
                                  ], finish_reason="tool_calls"))

        out = io.StringIO()
        with httpx.Client(transport=httpx.MockTransport(respond)) as http_client, patch.multiple(
            config, PLATFORM_LLM_API_KEY=self.api_key,
            PLATFORM_LLM_BASE_URL="https://configured.example/v1",
            PLATFORM_LLM_MODEL="configured-model",
            LLM_MAX_RETRIES=2, LLM_DISABLE_THINKING=True,
        ), patch("langchain_openai.ChatOpenAI", side_effect=lambda **kwargs: ChatOpenAI(
            http_client=http_client, **kwargs,
        )) as factory:
            status = check_platform_llm(out)
        self.assertEqual([call.kwargs["max_retries"] for call in factory.call_args_list], [0, 0])
        self.assertTrue(all(payload["thinking"] == {"type": "disabled"} for payload in payloads))
        self.assertNotIn(self.api_key, out.getvalue())
        return status, out.getvalue()

    def test_text_and_tool_calls_succeed(self):
        status, out = self.run_check()
        self.assertEqual(status, 0, out)
        self.assertIn("[OK] 文本调用", out)
        self.assertIn("prompt 8 / completion 2 / total 10", out)
        self.assertIn("[OK] 工具调用", out)

    def test_text_only_endpoint_fails_capability_check(self):
        status, out = self.run_check(tool_works=False, usage=False)
        self.assertEqual(status, 1, out)
        self.assertIn("[OK] 文本调用", out)
        self.assertIn("用量     = 未提供", out)
        self.assertIn("[FAIL] 工具调用", out)

    def test_timeout_does_not_retry(self):
        status, out = self.run_check(tool_times_out=True)
        self.assertEqual(status, 1, out)
        self.assertIn("[FAIL] 工具调用", out)

    def test_missing_key_never_constructs_model(self):
        out = io.StringIO()
        with patch.object(config, "PLATFORM_LLM_API_KEY", None), patch.object(llm, "_build_model") as build:
            self.assertEqual(check_platform_llm(out), 1)
        self.assertIn("PLATFORM_LLM_API_KEY", out.getvalue())
        build.assert_not_called()

    def test_text_uses_explicit_endpoint_for_thinking_options(self):
        with patch.multiple(config, PLATFORM_LLM_BASE_URL=None, LLM_DISABLE_THINKING=True), patch.object(
            llm, "_build_model",
        ) as build:
            model = build.return_value
            model.bind.return_value.invoke.return_value.content = " ok "
            client = llm.LLMClient(api_key=self.api_key, base_url="https://explicit.example/v1")
            self.assertEqual(client.complete_with_metadata("test")[0], "ok")
            self.assertEqual(build.call_args.kwargs["base_url"], "https://explicit.example/v1")
            self.assertEqual(model.bind.call_args.kwargs["extra_body"], {"thinking": {"type": "disabled"}})

    def test_missing_text_raises_model_error(self):
        with patch.object(llm, "_build_model") as build:
            build.return_value.bind.return_value.invoke.return_value.content = ""
            client = llm.LLMClient(api_key=self.api_key)
            with self.assertRaises(llm.LLMUnavailable):
                client.complete_with_metadata("test")

    def test_redact_masks_the_platform_key(self):
        with patch.object(config, "PLATFORM_LLM_API_KEY", "sk-test-secret"):
            self.assertEqual(llm.redact("boom sk-test-secret boom"), "boom *** boom")
            self.assertEqual(llm.redact("no secret here"), "no secret here")
        with patch.object(config, "PLATFORM_LLM_API_KEY", None):
            self.assertEqual(llm.redact("nothing to mask"), "nothing to mask")

    def test_stream_reply_emits_text_chunks_and_ignores_tool_output(self):
        """逐字输出：只转发模型写的文字，工具返回的内容不进正文。"""

        def respond(request):
            payload = json.loads(request.content)
            self.assertTrue(payload["stream"])
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text=stream_body([
                                      {"role": "assistant", "content": " 先休息"},
                                      {"role": "assistant", "content": "十分钟。\n"},
                                  ]))

        deltas = []
        with httpx.Client(transport=httpx.MockTransport(respond)) as transport_client, patch(
            "langchain_openai.ChatOpenAI", side_effect=lambda **kwargs: ChatOpenAI(
                http_client=transport_client, **kwargs,
            ),
        ):
            client = llm.LLMClient(api_key=self.api_key, base_url="https://configured.example/v1",
                                   model="test-model")
            text = client.stream_reply(
                [{"role": "user", "content": "test"}], system="test", on_text=deltas.append,
            )
        self.assertEqual("".join(deltas), " 先休息十分钟。\n")
        self.assertEqual(text, "".join(deltas))
        self.assertGreaterEqual(len(deltas), 2)

    def test_only_text_blocks_are_extracted_from_model_chunks(self):
        chunk = llm.AIMessageChunk(content=[
            {"type": "reasoning", "text": "internal reasoning"},
            {"type": "text", "text": "用户可见的正文"},
            {"type": "function_call", "text": "internal tool data"},
        ])
        self.assertEqual(llm._chunk_text(chunk), "用户可见的正文")


class MessageStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_deltas_reach_the_stream_before_done(self):
        async def submit(text, progress):
            await asyncio.to_thread(progress, "正在检查照片。")
            await asyncio.to_thread(text, "先观察")
            await asyncio.to_thread(text, "两小时。")
            return {"assistant_message": {"text": "先观察两小时。", "meta": {}}}

        async with aclosing(message_events(submit)) as stream:
            self.assertEqual(json.loads(await anext(stream)), {"type": "start"})
            self.assertEqual(json.loads(await anext(stream)), {"type": "progress_delta", "text": "正在检查照片。"})
            self.assertEqual(json.loads(await anext(stream)), {"type": "delta", "text": "先观察"})
            self.assertEqual(json.loads(await anext(stream)), {"type": "delta", "text": "两小时。"})
            done = json.loads(await anext(stream))
        self.assertEqual(done["type"], "done")
        self.assertEqual(done["data"]["assistant_message"]["text"], "先观察两小时。")

    async def test_application_error_ends_the_stream_with_one_event(self):
        from core.exceptions import ApplicationError

        async def submit(text, _progress):
            await asyncio.to_thread(text, "半句")
            raise ApplicationError(409, "回复已取消")

        async with aclosing(message_events(submit)) as stream:
            self.assertEqual(json.loads(await anext(stream)), {"type": "start"})
            self.assertEqual(json.loads(await anext(stream))["type"], "delta")
            error = json.loads(await anext(stream))
        self.assertEqual(error, {"type": "error", "status": 409, "detail": "回复已取消"})
