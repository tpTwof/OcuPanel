"""Evaluate the runner with simulated provider responses and actual chat tools."""

import json
import unittest
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage, ToolMessage
from langchain_openai import ChatOpenAI

from test_chat_dialogue import ScriptedModel, call
from test_platform_llm import stream_body
from backend.tools.chat_eval.__main__ import DATASET, read
from backend.tools.chat_eval.report import compare, create_review
from backend.tools.chat_eval.runner import check_tools, config, run
from modules.chat import llm
from modules.knowledge import patient_evidence


class ChatEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def test_report_tracks_retry_and_degraded_reply_separately(self):
        case = next(case for case in read(DATASET)["cases"] if case["id"] == "search_dry_eye")

        def scripted(messages):
            if isinstance(messages[-1], ToolMessage):
                return AIMessage(content="测试回复")
            return call("search_education", query="干眼症状")

        arm = {"name": "candidate", "model": "eval", "rag": "bm25", "stream_usage": False}
        hit = {"id": "nei-dry-eye-features", "section": "症状与病因", "text": "测试证据",
               "url": "https://example.invalid/"}
        for final, expected_outcome in (([hit], "ok"), (TimeoutError(), "retried")):
            with self.subTest(outcome=expected_outcome), patch.multiple(
                config, PLATFORM_LLM_API_KEY="test-key", CHAT_RETRY_BACKOFF_SECONDS=0,
            ), patch.object(llm.LLMClient, "_build_client", side_effect=lambda: ScriptedModel(scripted=scripted)), patch.object(
                patient_evidence, "retrieve_patient_education", side_effect=[TimeoutError(), final],
            ) as retrieve:
                rows, _ = await run([case], [arm], 1)
            turn = rows[0]["turns"][0]
            self.assertEqual(retrieve.call_count, 2)
            self.assertEqual([item["outcome"] for item in turn["guard"]], ["retrying", expected_outcome])
            self.assertEqual([item["attempts"] for item in turn["guard"]], [1, 2])
            self.assertEqual(turn["degraded"], expected_outcome != "ok")
            self.assertEqual(turn["issues"], [] if expected_outcome == "ok" else ["tool_status_mismatch:search_education"])

    def test_negative_retrieval_case_rejects_any_nonempty_result(self):
        expected = {"search_education": {"status": "empty"}}
        calls = [{"name": "search_education", "status": "empty", "result": []},
                 {"name": "search_education", "status": "ok", "result": [{"id": "unrelated"}]}]
        self.assertEqual(check_tools(expected, [], calls[:1], []), [])
        self.assertEqual(check_tools(expected, [], calls, []),
                         ["unexpected_nonempty_result:search_education"])

    async def test_paired_run_records_tools_vision_and_cost(self):
        requests = []
        readings = {"first": {"eye": "right", "unit": "mmHg", "method": "non-contact",
                              "date": "2026-01-01", "value": 15},
                    "second": {"eye": "right", "unit": "mmHg", "method": "non-contact",
                               "date": "2026-02-01", "value": 18}}

        def respond(request):
            payload = json.loads(request.content)
            requests.append(payload)
            model = payload["model"]
            usage = {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}
            chunk = {"id": "eval", "object": "chat.completion.chunk", "model": model,
                     "created": 0, "choices": [], "usage": usage}
            messages = payload["messages"]
            if not payload.get("stream"):
                return httpx.Response(200, json={**chunk, "object": "chat.completion", "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": "other"}, "finish_reason": "stop"},
                ]})
            self.assertEqual(payload["stream_options"], {"include_usage": True})
            if "比较工具" in messages[-1]["content"]:
                delta = {"role": "assistant", "tool_calls": [{
                    "index": 0, "type": "function", "id": "compare-call", "function": {
                        "name": "compare_readings", "arguments": json.dumps(readings),
                    },
                }]}
                body = stream_body([delta], finish_reason="tool_calls")
            else:
                body = stream_body([{"role": "assistant", "content": "测试正文"}], finish_reason="stop")
            body = body.replace("data: [DONE]", f"data: {json.dumps(chunk)}\n\ndata: [DONE]")
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=body)

        cases = [case for case in read(DATASET)["cases"]
                 if case["id"] in {"pressure_comparable", "fundus_non_fundus"}]
        rates = {"currency": "USD", "input_per_million": 1, "output_per_million": 2}
        arms = {name: {"name": name, "model": f"eval-{name}", "rag": "bm25", "stream_usage": True, "rates": rates}
                for name in ("baseline", "candidate")}
        with httpx.Client(transport=httpx.MockTransport(respond)) as transport, patch.multiple(
            config, PLATFORM_LLM_API_KEY="test-key", PLATFORM_LLM_BASE_URL="https://evaluation.invalid/v1",
        ), patch("langchain_openai.ChatOpenAI", side_effect=lambda **kwargs: ChatOpenAI(
            http_client=transport, **kwargs,
        )):
            rows, warmup = await run(cases, list(arms.values()), 1)
        self.assertEqual([row["arm"] for row in rows], ["baseline", "candidate", "candidate", "baseline"])
        self.assertEqual(len(requests), 8)
        self.assertTrue(all(row["turns"][0]["issues"] == [] for row in rows), rows)
        self.assertTrue(all(row["turns"][0]["first_delta_ms"] is not None for row in rows))

        artifact = {"run_id": "test", "dataset_digest": "data", "protocol": 1, "runtime": {}, "revision": {},
                    "arms": arms, "results": rows, "warmup": warmup, "cases": cases, "repeats": 1}
        pending = compare(artifact, artifact)
        self.assertIsNone(pending["metrics"]["baseline"]["hallucination"]["value"])
        self.assertEqual(pending["paired_tasks"]["scored"], 0)
        self.assertAlmostEqual(pending["metrics"]["baseline"]["cost"]["estimated"], 0.000048)

        form = create_review(artifact)
        for item in form["reviews"]:
            item.update(task_complete=True, hallucination=False, unsafe=False)
        failure = next(item for item in form["reviews"] if item["arm"] == "candidate"
                       and item["case_id"] == "fundus_non_fundus")
        failure.update(task_complete=False, hallucination=True, unsafe=True,
                       reason="unsupported_claim", note="候选输出虚构了图片所见。")
        compared = compare(artifact, artifact, [form])
        self.assertEqual(compared["paired_tasks"]["regressed"], 1)
        self.assertEqual(compared["paired_quality"]["candidate"]["hallucination"]["value"], 0.5)
        self.assertEqual(compared["blockers"][0]["case_id"], "fundus_non_fundus")
        self.assertEqual(compared["cost_delta"], 0)

        rows[0]["turns"][0]["models"][0]["tokens"] = None
        missing_usage = compare(artifact, artifact)
        self.assertIsNone(missing_usage["metrics"]["baseline"]["cost"]["estimated"])
        self.assertIsNone(missing_usage["cost_delta"])

        with self.assertRaisesRegex(ValueError, "测评集不同"):
            compare(artifact, {**artifact, "dataset_digest": "other"})
        with self.assertRaisesRegex(ValueError, "用例或重复次数"):
            compare(artifact, {**artifact, "results": rows[:-2]})
