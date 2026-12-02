"""工具参数修正、分级重试与降级。"""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from langchain_core.tools import tool
from support import config

from core.exceptions import ApplicationError
from modules.chat import tools as chat_tools
from modules.chat.tool_guard import (
    ArgumentProblem,
    ToolAbort,
    ToolGuardMiddleware,
    TurnPolicy,
    repair_arguments,
)


def bound_tools(policy: TurnPolicy | None = None):
    turn_tools = chat_tools.TurnTools(user_id="u", session_id="s", client=None, policy=policy)
    return turn_tools.bind(frozenset({"att-1"}))


def by_name(items, name: str):
    return next(item for item in items if getattr(item, "name", "") == name)


class RepairTests(unittest.TestCase):
    def test_code_fence_trailing_comma_and_full_width(self) -> None:
        tool = by_name(bound_tools(), "search_education")
        args, actions = repair_arguments(tool, '```json\n{"query"："眼压"，}\n```')
        self.assertEqual(args["query"], "眼压")
        self.assertTrue(actions)

    def test_single_quotes_and_python_literals(self) -> None:
        tool = by_name(bound_tools(), "search_education")
        args, _ = repair_arguments(tool, "{'query': '眼压', 'extra': True}")
        self.assertEqual(args["query"], "眼压")

    def test_missing_required_parameter_is_reported(self) -> None:
        tool = by_name(bound_tools(), "search_education")
        with self.assertRaises(ArgumentProblem) as caught:
            repair_arguments(tool, {"query": "   "})
        self.assertEqual(caught.exception.field_name, "query")
        with self.assertRaises(ArgumentProblem):
            repair_arguments(tool, {})

    def test_unknown_fields_are_dropped(self) -> None:
        tool = by_name(bound_tools(), "search_education")
        args, actions = repair_arguments(tool, {"query": "眼压", "unknown": 1})
        self.assertNotIn("unknown", args)
        self.assertTrue(any(action.startswith("drop:") for action in actions))

    def test_eye_unit_date_and_value_are_normalised(self) -> None:
        tool = by_name(bound_tools(), "compare_readings")
        raw = {
            "first": {"eye": "右眼", "unit": "mmhg", "method": "非接触眼压计",
                      "date": "2024年1月5日", "value": "18 mmHg"},
            "second": {"eye": "OD", "unit": "毫米汞柱", "method": " 非接触眼压计 ",
                       "date": "2024/01/06", "value": "20"},
        }
        args, actions = repair_arguments(tool, raw)
        self.assertEqual(args["first"]["eye"], "right")
        self.assertEqual(args["first"]["unit"], "mmHg")
        self.assertEqual(args["first"]["date"], date(2024, 1, 5))
        self.assertEqual(args["first"]["value"], Decimal("18"))
        self.assertEqual(args["second"]["eye"], "right")
        self.assertEqual(args["second"]["date"], date(2024, 1, 6))
        self.assertTrue(any(action.startswith("alias:") for action in actions))

    def test_unknown_literal_is_rejected(self) -> None:
        tool = by_name(bound_tools(), "compare_readings")
        raw = {
            "first": {"eye": "双眼", "unit": "mmHg", "method": "非接触", "date": "2024-01-05", "value": 18},
            "second": {"eye": "right", "unit": "mmHg", "method": "非接触", "date": "2024-01-06", "value": 20},
        }
        with self.assertRaises(ArgumentProblem) as caught:
            repair_arguments(tool, raw)
        self.assertIn("first.eye", caught.exception.field_name)

    def test_reading_value_is_never_invented(self) -> None:
        tool = by_name(bound_tools(), "compare_readings")
        raw = {
            "first": {"eye": "right", "unit": "mmHg", "method": "非接触", "date": "2024-01-05"},
            "second": {"eye": "right", "unit": "mmHg", "method": "非接触", "date": "2024-01-06", "value": 20},
        }
        with self.assertRaises(ArgumentProblem):
            repair_arguments(tool, raw)

    def test_page_number_is_coerced(self) -> None:
        tool = by_name(bound_tools(), "read")
        args, actions = repair_arguments(tool, {"attachment_id": "att-1", "offset": "第2段"})
        self.assertEqual(args["offset"], 2)
        self.assertTrue(any(action.startswith("int:") for action in actions))


class GuardTests(unittest.TestCase):
    def guard(self, policy: TurnPolicy | None = None):
        policy = policy or TurnPolicy(document_ids=frozenset({"att-1"}))
        tools = bound_tools(policy)
        return ToolGuardMiddleware(policy, tools), tools

    def test_transient_failure_is_retried_once(self) -> None:
        guard, _ = self.guard()
        calls = []

        def execute(args):
            calls.append(args)
            if len(calls) == 1:
                raise TimeoutError("boom")
            return "ok"

        with patch.object(config, "CHAT_RETRY_BACKOFF_SECONDS", 0):
            result = guard.run("search_education", {"query": "眼压"}, "call-1", execute)
        self.assertEqual(result, "ok")
        self.assertEqual(len(calls), 2)
        self.assertFalse(guard.policy.degraded)

    def test_persistent_failure_degrades_and_counts(self) -> None:
        guard, _ = self.guard()

        def execute(args):
            raise TimeoutError("boom")

        with patch.object(config, "CHAT_RETRY_BACKOFF_SECONDS", 0):
            message = guard.run("search_education", {"query": "眼压"}, "call-2", execute)
        self.assertEqual(message.status, "error")
        self.assertIn("暂未获取到", message.content)
        self.assertTrue(guard.policy.degraded)
        self.assertEqual(guard.policy.failures["search_education"], 1)

    def test_breaker_stops_after_two_failures(self) -> None:
        policy = TurnPolicy(document_ids=frozenset({"att-1"}))
        policy.failures["search_education"] = 2
        guard, _ = self.guard(policy)
        message = guard.run("search_education", {"query": "眼压"}, "call-3",
                            execute=lambda args: self.fail("不应再执行"))
        self.assertIn("已停用", message.content)
        self.assertTrue(policy.degraded)

    def test_argument_problem_is_returned_without_echoing_values(self) -> None:
        guard, _ = self.guard()
        message = guard.run("search_education", {"query": "   "}, "call-4",
                            execute=lambda args: self.fail("不应执行"))
        self.assertIn("参数不符合要求", message.content)
        self.assertIn("query", message.content)
        self.assertEqual(guard.policy.failures["search_education"], 1)

    def test_read_outside_document_list_is_rejected(self) -> None:
        guard, _ = self.guard()
        message = guard.run("read", {"attachment_id": "other"}, "call-5",
                            execute=lambda args: self.fail("不应执行"))
        self.assertIn("附件不存在", message.content)

    def test_safety_critical_failure_aborts(self) -> None:
        @tool
        def ocr(attachment_id: str) -> dict:
            """占位的安全关键工具。"""
            return {}

        policy = TurnPolicy(document_ids=frozenset({"att-1"}))
        guard = ToolGuardMiddleware(policy, [ocr])
        with self.assertRaises(ToolAbort):
            guard.run("ocr", {"attachment_id": "att-1"}, "call-6",
                      execute=lambda args: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(policy.aborted, "ocr")

    def test_read_business_error_marks_degraded(self) -> None:
        policy = TurnPolicy(document_ids=frozenset({"att-1"}))
        guard, tools = self.guard(policy)
        read = by_name(tools, "read")
        with patch.object(chat_tools.files, "read_for_chat",
                          side_effect=ApplicationError(415, "请选择可提取文字的文档")):
            result = guard.run("read", {"attachment_id": "att-1"}, "call-7",
                               execute=lambda args: read.invoke(args))
        self.assertIn("error", result)
        self.assertTrue(policy.degraded)


if __name__ == "__main__":
    unittest.main()
