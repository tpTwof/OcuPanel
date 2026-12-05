"""上下文预算：历史选择、输入上限、文档分段读取与输出上限。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import AIMessageChunk
from pydantic import ValidationError
from support import config

from modules.chat import budget, llm, schemas, tools, transcript


def message(message_id: str, role: str, text: str, *, reply_to: str | None = None) -> dict:
    return {"id": message_id, "role": role, "text": text, "reply_to": reply_to,
            "meta": {}, "kind": "conversation"}


def dialogue(turns: int, user_chars: int, assistant_chars: int) -> list[dict]:
    messages: list[dict] = []
    for index in range(turns):
        messages.append(message(f"u{index}", "user", f"第{index}轮：" + "眼" * user_chars))
        messages.append(message(f"a{index}", "assistant", "答" * assistant_chars, reply_to=f"u{index}"))
    return messages


class BudgetTests(unittest.TestCase):
    def test_estimate_and_fit(self) -> None:
        self.assertEqual(budget.estimate_tokens(""), 0)
        self.assertGreater(budget.estimate_tokens("眼睛干涩"), 0)
        piece, truncated = budget.fit("眼" * 2000, 100)
        self.assertTrue(truncated)
        self.assertLessEqual(budget.estimate_tokens(piece), 100)
        whole, truncated = budget.fit("短句", 100)
        self.assertFalse(truncated)
        self.assertEqual(whole, "短句")


class HistoryBudgetTests(unittest.TestCase):
    def test_old_turns_are_dropped_within_budget(self) -> None:
        messages = dialogue(100, user_chars=200, assistant_chars=600)
        with patch.object(config, "CHAT_HISTORY_TOKENS", 8000), \
                patch.object(config, "CHAT_RECENT_TURNS", 8):
            selected, stats = transcript.select_history(messages)
        self.assertEqual(stats["turns_total"], 100)
        self.assertLess(stats["turns_kept"], 100)
        self.assertGreater(stats["turns_dropped"], 0)
        self.assertLessEqual(stats["tokens"], 8000)
        self.assertEqual(selected[-2]["content"], messages[-2]["text"])
        self.assertEqual(selected[-1]["content"], messages[-1]["text"])

    def test_recent_turns_stay_verbatim_when_budget_allows(self) -> None:
        messages = dialogue(10, user_chars=100, assistant_chars=200)
        with patch.object(config, "CHAT_HISTORY_TOKENS", 100_000), \
                patch.object(config, "CHAT_RECENT_TURNS", 8):
            selected, stats = transcript.select_history(messages)
        self.assertEqual(stats["turns_kept"], 10)
        self.assertNotIn("【历史摘录】", "".join(item["content"] for item in selected))

    def test_latest_turn_keeps_user_when_over_budget(self) -> None:
        messages = [
            message("u0", "user", "我的眼睛很干"),
            message("a0", "assistant", "答" * 5000, reply_to="u0"),
        ]
        with patch.object(config, "CHAT_HISTORY_TOKENS", 300), \
                patch.object(config, "CHAT_RECENT_TURNS", 8):
            selected, stats = transcript.select_history(messages)
        self.assertEqual(selected[0]["content"], "我的眼睛很干")
        self.assertLess(len(selected[1]["content"]), 5000)
        self.assertEqual(stats["tokens"] <= 300, True)


class InputLimitTests(unittest.TestCase):
    def test_input_accepts_sixteen_thousand_characters(self) -> None:
        self.assertEqual(config.CHAT_INPUT_MAX_CHARS, 16000)
        schemas.MessageRequest(client_message_id="m-1", text="字" * 16000)
        with self.assertRaises(ValidationError):
            schemas.MessageRequest(client_message_id="m-2", text="字" * 16001)


class FakeVision:
    def __init__(self, text: str) -> None:
        self.text = text

    def vision(self, instructions: str, data_url: str) -> str:
        return self.text


class DocumentToolTests(unittest.TestCase):
    def read_tool(self, turn_tools: tools.TurnTools):
        bound = turn_tools.bind(frozenset({"att-1"}))
        return next(item for item in bound if item.name == "read")

    def test_read_returns_explicit_truncation_and_offset(self) -> None:
        text = "眼" * 40_000
        with patch.object(tools.files, "read_for_chat", return_value={"name": "报告.txt", "content": text}), \
                patch.object(config, "CHAT_TOOL_OUTPUT_TOKENS", 1000), \
                patch.object(config, "CHAT_TOOL_TOTAL_TOKENS", 12_000):
            turn_tools = tools.TurnTools(user_id="u", session_id="s", client=None)
            read = self.read_tool(turn_tools)
            first = read.invoke({"attachment_id": "att-1"})
            self.assertTrue(first["truncated"])
            self.assertEqual(first["total_chars"], 40_000)
            self.assertGreater(first["next_offset"], 0)
            self.assertLess(first["next_offset"], 40_000)
            second = read.invoke({"attachment_id": "att-1", "offset": first["next_offset"]})
        self.assertEqual(second["offset"], first["next_offset"])
        self.assertEqual(second["content"], text[second["offset"]: second["offset"] + len(second["content"])])
        self.assertLessEqual(turn_tools.tool_tokens, 2 * 1000)

    def test_tool_budget_stops_further_reads(self) -> None:
        with patch.object(tools.files, "read_for_chat",
                          return_value={"name": "报告.txt", "content": "眼" * 40_000}), \
                patch.object(config, "CHAT_TOOL_OUTPUT_TOKENS", 5000), \
                patch.object(config, "CHAT_TOOL_TOTAL_TOKENS", 800):
            turn_tools = tools.TurnTools(user_id="u", session_id="s", client=None)
            read = self.read_tool(turn_tools)
            first = read.invoke({"attachment_id": "att-1"})
            second = read.invoke({"attachment_id": "att-1", "offset": first["next_offset"]})
        self.assertIn("error", second)
        self.assertLessEqual(turn_tools.tool_tokens, 800)

    def test_ocr_marks_truncation_and_next_page(self) -> None:
        image = SimpleNamespace(name="scan.png", mime="image/png", data=b"x", page_count=3, frame_count=1)
        with patch.object(tools, "image_for_ocr", return_value=image), \
                patch.object(config, "CHAT_TOOL_OUTPUT_TOKENS", 1000), \
                patch.object(config, "CHAT_TOOL_TOTAL_TOKENS", 12_000):
            turn_tools = tools.TurnTools(user_id="u", session_id="s",
                                         client=FakeVision("字" * 30_000))
            result = turn_tools.ocr("att-1", page=1)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["total_chars"], 30_000)
        self.assertEqual(result["next_page"], 2)
        self.assertTrue(result["readable"])


class FakeModel:
    def __init__(self) -> None:
        self.update: dict | None = None

    def model_copy(self, update: dict):
        self.update = update
        return self


class FakeAgent:
    def stream(self, payload, config, stream_mode, version):
        yield {"data": [AIMessageChunk(
            content="好的",
            usage_metadata={"input_tokens": 12, "output_tokens": 3, "total_tokens": 15,
                            "input_token_details": {"cache_read": 5}},
        )]}


class StreamBudgetTests(unittest.TestCase):
    def test_output_limit_and_usage_are_applied(self) -> None:
        model = FakeModel()
        captured = {}

        def create_agent(built, *, tools, system_prompt, middleware=()):
            captured["model"] = built
            return FakeAgent()

        with patch.object(llm.LLMClient, "_build_client", return_value=model), \
                patch("langchain.agents.create_agent", side_effect=create_agent):
            client = llm.LLMClient(api_key="test-key")
            with self.assertLogs("modules.chat.llm", level="INFO") as logs:
                text = client.stream_reply([{"role": "user", "content": "hi"}], system="s")
        self.assertEqual(text, "好的")
        self.assertEqual(captured["model"].update["max_tokens"], config.CHAT_OUTPUT_TOKENS)
        self.assertIn("prompt_tokens=12", "\n".join(logs.output))
        self.assertIn("cached_tokens=5", "\n".join(logs.output))

    def test_invalid_tool_arguments_are_retried_once(self) -> None:
        runs = []

        class RetryAgent:
            def stream(self, payload, config, stream_mode, version):
                runs.append(payload["messages"])
                if len(runs) == 1:
                    yield {"data": [AIMessageChunk(
                        content="",
                        invalid_tool_calls=[{"name": "search_education", "args": '{"query": ',
                                             "id": "call-1", "error": "bad json"}],
                    )]}
                else:
                    yield {"data": [AIMessageChunk(content="重新生成后的回复。")]}

        with patch.object(llm.LLMClient, "_build_client", return_value=FakeModel()), \
                patch("langchain.agents.create_agent", return_value=RetryAgent()):
            client = llm.LLMClient(api_key="test-key")
            text = client.stream_reply([{"role": "user", "content": "hi"}], system="s")
        self.assertEqual(text, "重新生成后的回复。")
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[1][-1]["role"], "user")
        self.assertIn("不是合法 JSON", runs[1][-1]["content"])


if __name__ == "__main__":
    unittest.main()
