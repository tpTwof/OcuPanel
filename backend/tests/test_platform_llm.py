"""平台模型自检通过 LangChain 执行，两条调用路径均不依赖网络。"""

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
from modules.chat.agent import Ask
from modules.chat.streaming import message_events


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
            message = {"role": "assistant", "content": "ok"}
            finish_reason = "stop"
            if payload.get("tools"):
                if tool_times_out:
                    raise httpx.ReadTimeout("timed out", request=request)
                if not tool_works:
                    return httpx.Response(400, json={"error": {"message": f"tools disabled: {self.api_key}"}})
                message = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": "call_check",
                        "type": "function",
                        "function": {
                            "name": payload["tools"][0]["function"]["name"],
                            "arguments": json.dumps({"question_key": "smoke_test"}),
                        },
                    }],
                }
                finish_reason = "tool_calls"
            response = {
                "id": "chatcmpl-check", "object": "chat.completion", "created": 0,
                "model": "configured-model",
                "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
            }
            if usage:
                response["usage"] = {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}
            return httpx.Response(200, json=response)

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
        self.assertEqual(len(payloads), 2)
        self.assertEqual([call.kwargs["max_retries"] for call in factory.call_args_list], [0, 0])
        self.assertTrue(payloads[1]["tools"])
        self.assertTrue(all(payload["thinking"] == {"type": "disabled"} for payload in payloads))
        self.assertNotIn(self.api_key, out.getvalue())
        return status, out.getvalue()

    def test_text_and_structured_action_succeed(self):
        status, out = self.run_check()
        self.assertEqual(status, 0, out)
        self.assertIn("[OK] 文本调用", out)
        self.assertIn("prompt 8 / completion 2 / total 10", out)
        self.assertIn("[OK] 结构化动作", out)

    def test_text_only_endpoint_fails_capability_check(self):
        status, out = self.run_check(tool_works=False, usage=False)
        self.assertEqual(status, 1, out)
        self.assertIn("[OK] 文本调用", out)
        self.assertIn("用量     = 未提供", out)
        self.assertIn("[FAIL] 结构化动作", out)

    def test_timeout_does_not_retry(self):
        status, out = self.run_check(tool_times_out=True)
        self.assertEqual(status, 1, out)
        self.assertIn("[FAIL] 结构化动作", out)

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
            self.assertEqual(client.complete("test"), "ok")
            self.assertEqual(build.call_args.kwargs["base_url"], "https://explicit.example/v1")
            self.assertEqual(model.bind.call_args.kwargs["extra_body"], {"thinking": {"type": "disabled"}})

    def test_missing_text_and_structured_result_raise_model_error(self):
        with patch.object(llm, "_build_model") as build, patch("langchain.agents.create_agent") as agent:
            model = build.return_value
            model.bind.return_value.invoke.return_value.content = ""
            agent.return_value.invoke.return_value = {}
            client = llm.LLMClient(api_key=self.api_key)
            with self.assertRaises(llm.LLMUnavailable):
                client.complete("test")
            with self.assertRaises(llm.LLMUnavailable):
                client.agent_action([{"role": "user", "content": "test"}], system="test", schema=Ask)

    def test_agent_stream_uses_provider_chunks_and_keeps_the_validated_action(self):
        def respond(request):
            payload = json.loads(request.content)
            self.assertTrue(payload["stream"])
            name = payload["tools"][0]["function"]["name"]
            chunks = [
                ({"role": "assistant", "tool_calls": [{
                    "index": 0, "type": "function", "id": "call_check",
                    "function": {"name": name, "arguments": '{"question_key":'},
                }]}, None),
                ({"tool_calls": [{"index": 0, "function": {"arguments": '"smoke_test"}'}}]}, None),
                ({}, "tool_calls"),
            ]
            events = []
            for delta, finish_reason in chunks:
                event = {"id": "check", "object": "chat.completion.chunk", "created": 0,
                         "model": "test-model", "choices": [
                             {"index": 0, "delta": delta, "finish_reason": finish_reason},
                         ]}
                events.append(f"data: {json.dumps(event)}\n\n")
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text="".join(events) + "data: [DONE]\n\n")

        phases = []
        with httpx.Client(transport=httpx.MockTransport(respond)) as transport_client, patch(
            "langchain_openai.ChatOpenAI", side_effect=lambda **kwargs: ChatOpenAI(
                http_client=transport_client, **kwargs,
            ),
        ):
            client = llm.LLMClient(api_key=self.api_key, base_url="https://configured.example/v1",
                                   model="test-model")
            action = client.agent_action(
                [{"role": "user", "content": "test"}], system="test", schema=Ask,
                on_model_chunk=lambda: phases.append("generating"),
            )
        self.assertEqual(phases, ["generating"])
        self.assertEqual(action, Ask(question_key="smoke_test"))


class MessageStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_progress_reaches_stream_while_submission_is_still_running(self):
        release = asyncio.Event()

        async def submit(progress):
            await asyncio.to_thread(progress, "generating")
            await release.wait()
            return {"assistant_message": {"text": "approved", "meta": {}},
                    "card": {"level": "undetermined"}}

        async with aclosing(message_events(submit)) as stream:
            self.assertEqual(json.loads(await anext(stream)), {"type": "start"})
            progress = await asyncio.wait_for(anext(stream), timeout=2)
            self.assertEqual(json.loads(progress), {"type": "progress", "phase": "generating"})
            release.set()
            self.assertEqual(json.loads(await anext(stream))["text"], "approved")
            self.assertEqual(json.loads(await anext(stream))["type"], "done")
