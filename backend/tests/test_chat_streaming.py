"""NDJSON 流式事件契约：正常流、预期错误、未预期异常脱敏与取消透传。"""

from __future__ import annotations

import asyncio
import json
from unittest import IsolatedAsyncioTestCase

import support  # noqa: F401
from core.exceptions import ApplicationError
from modules.chat import streaming


async def _collect(submit) -> list[dict]:
    events = []
    async for line in streaming.message_events(submit):
        events.append(json.loads(line))
    return events


class ChatStreamingTests(IsolatedAsyncioTestCase):
    async def test_normal_stream_emits_start_deltas_and_done(self):
        async def submit(on_text, on_progress):
            on_progress("正在整理")
            on_text("第一段")
            on_text("第二段")
            return {"assistant_message": {"text": "第一段第二段"}}

        events = await _collect(submit)
        self.assertEqual([e["type"] for e in events], ["start", "progress_delta", "delta", "delta", "done"])
        self.assertEqual(events[-1]["data"], {"assistant_message": {"text": "第一段第二段"}})

    async def test_application_error_emits_error_without_done(self):
        async def submit(on_text, on_progress):
            raise ApplicationError(503, "模型服务暂时不可用")

        events = await _collect(submit)
        self.assertEqual([e["type"] for e in events], ["start", "error"])
        self.assertEqual(events[1]["status"], 503)
        self.assertEqual(events[1]["detail"], "模型服务暂时不可用")

    async def test_unexpected_exception_after_delta_emits_redacted_500_without_done(self):
        secret = "patient-secret-text-sk-12345"

        async def submit(on_text, on_progress):
            on_text("部分回复")
            raise RuntimeError(f"boom: {secret}")

        with self.assertLogs(streaming.logger, level="WARNING") as logs:
            events = await _collect(submit)

        self.assertEqual([e["type"] for e in events], ["start", "delta", "error"])
        self.assertEqual(events[1]["text"], "部分回复")
        self.assertEqual(events[2]["status"], 500)
        self.assertNotIn(secret, events[2]["detail"])
        self.assertTrue(all(secret not in line for line in logs.output))
        self.assertTrue(any("RuntimeError" in line for line in logs.output))

    async def test_cancellation_is_not_swallowed(self):
        cancelled = False

        async def submit(on_text, on_progress):
            nonlocal cancelled
            on_text("已开始")
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled = True
                raise

        gen = streaming.message_events(submit)
        self.assertEqual(json.loads(await anext(gen))["type"], "start")
        self.assertEqual(json.loads(await anext(gen))["type"], "delta")

        with self.assertRaises(asyncio.CancelledError):
            await gen.athrow(asyncio.CancelledError())
        self.assertTrue(cancelled)
