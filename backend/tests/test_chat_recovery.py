"""多步任务：run/step 存档、会话详情 pending 与中断恢复。"""

from __future__ import annotations

import io
import json
import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage, ToolMessage
from PIL import Image
from test_chat_dialogue import ScriptedModel, call
from test_chat_routes import ApiTestCase

from core import config, db
from modules.chat import llm, repository, service, tools as chat_tools
from modules.chat.schemas import MessageRequest

ADVICE = (
    "紧急程度\n预约门诊\n\n"
    "现在做什么及最晚何时\n本周内到眼科门诊\n\n"
    "可做的自护\n减少连续用眼\n\n"
    "何时升级\n视力突然下降\n\n"
    "已知情况与缺项\n已知：眼压偏高。缺项：复查日期。"
)
QUESTION = "最近一次眼压是哪天测的？"


class RecoveryTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.headers = self.login_headers()
        created = self.client.post("/api/patient/sessions", headers=self.headers, json={})
        self.session_id = created.json()["session"]["session_id"]

    def model(self, callback):
        scripted = ScriptedModel(scripted=callback)
        self.stack.enter_context(
            patch.object(service, "platform_client", return_value=llm.LLMClient("fake")))
        self.stack.enter_context(
            patch.object(llm.LLMClient, "_build_client", return_value=scripted))
        return scripted

    def upload(self, name: str, data: bytes) -> str:
        response = self.client.post(
            f"/api/patient/sessions/{self.session_id}/attachments",
            headers=self.headers, files={"files": (name, data)},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["attachments"][-1]["attachment_id"]

    def send(self, client_id: str, **payload):
        response = self.client.post(
            f"/api/patient/sessions/{self.session_id}/messages",
            headers={**self.headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": client_id, **payload},
        )
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[-1]["type"], "done", response.text)
        return events[-1]["data"]

    def detail(self) -> dict:
        response = self.client.get(f"/api/patient/sessions/{self.session_id}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_advice_turn_records_run_and_tool_step(self) -> None:
        attachment = self.upload("report.txt", "眼压 22mmHg，检查日期 2026-11-20".encode("utf-8"))
        state = {"delivered": False}

        def script(messages):
            if isinstance(messages[-1], ToolMessage):
                state["delivered"] = True
                return AIMessage(content=ADVICE)
            return call("read", attachment_id=attachment)

        self.model(script)
        self.send("advice-1", text="帮我看看眼压", want_advice=True, attachment_ids=[attachment])
        self.assertTrue(state["delivered"])
        run = repository.get_run(self.session_id, "advice-1")
        self.assertIsNotNone(run)
        self.assertEqual(run["flow"], "advice")
        self.assertEqual(run["status"], "done")
        steps = repository.list_steps(run["run_id"])
        self.assertEqual([step["kind"] for step in steps], ["tool"])
        self.assertTrue(steps[0]["step_key"].startswith("tool:read:"))
        self.assertEqual(steps[0]["output"]["total_chars"], len("眼压 22mmHg，检查日期 2026-11-20"))

    def test_question_turn_waits_for_user_and_is_not_pending(self) -> None:
        self.model(lambda messages: AIMessage(content=QUESTION))
        data = self.send("ask-1", text="给我建议", want_advice=True)
        self.assertTrue(data["assistant_message"]["meta"].get("advice_pending"))
        run = repository.get_run(self.session_id, "ask-1")
        self.assertEqual(run["status"], "waiting_user")
        self.assertEqual(run["state"]["pending_question"], QUESTION)
        self.assertEqual(self.detail()["pending"], [])

    def test_pending_lists_running_run_and_marks_stale(self) -> None:
        run = repository.create_run(self.session_id, "pending-1", "advice")
        fresh = self.detail()["pending"]
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0]["client_message_id"], "pending-1")
        self.assertFalse(fresh[0]["stale"])
        with db.connect() as conn:
            conn.execute(
                "UPDATE care_runs SET updated_at = ? WHERE id = ?",
                (db.now() - config.CHAT_TURN_STALE_SECONDS - 60, run["run_id"]),
            )
        stale = self.detail()["pending"][0]
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["flow"], "advice")

    def test_resume_continues_with_step_context(self) -> None:
        run = repository.create_run(
            self.session_id, "resume-1", "advice",
            state={"request": {"text": "帮我看看眼压", "attachment_ids": [],
                               "want_advice": True, "skill": None}},
        )
        repository.record_step(run["run_id"], "tool:read:abc123", "tool", "abc123",
                               {"total_chars": 120, "truncated": True, "next_offset": 80})
        with db.connect() as conn:
            conn.execute("UPDATE care_runs SET updated_at = ? WHERE id = ?",
                         (db.now() - config.CHAT_TURN_STALE_SECONDS - 60, run["run_id"]))
        repository.start_turn(self.session_id, "resume-1")
        with db.connect() as conn:
            conn.execute("UPDATE care_turns SET updated_at = ? WHERE session_id = ? AND client_message_id = ?",
                         (db.now() - config.CHAT_TURN_STALE_SECONDS - 60, self.session_id, "resume-1"))

        seen = {}

        def script(messages):
            context = json.loads(messages[-1].content)
            seen.update(context)
            return AIMessage(content=ADVICE)

        self.model(script)
        # 刷新后前端只带 client_message_id 与 resume：原话与附件从 run 快照恢复。
        data = self.send("resume-1", resume=True)
        self.assertEqual(seen["message"], "帮我看看眼压")
        self.assertEqual(data["assistant_message"]["kind"], "advice")
        self.assertIn("run", seen)
        self.assertIn("tool:read:abc123", seen["run"]["completed_steps"])
        self.assertIn("tool:read:abc123", seen["run"]["do_not_repeat"])
        self.assertEqual(repository.get_run(self.session_id, "resume-1")["status"], "done")

    def test_deleting_session_removes_runs_and_steps(self) -> None:
        run = repository.create_run(self.session_id, "cascade-1", "advice")
        repository.record_step(run["run_id"], "tool:read:cascade", "tool", "cascade", {})
        self.client.delete(f"/api/patient/sessions/{self.session_id}", headers=self.headers)
        self.assertIsNone(repository.get_run(self.session_id, "cascade-1"))
        self.assertEqual(repository.list_steps(run["run_id"]), [])

    def test_skill_steps_are_cached_and_not_paid_twice(self) -> None:
        class FakeTools:
            def __init__(self):
                self.calls = 0

            def inspect_image(self, attachment_id):
                self.calls += 1
                return {"image_type": "fundus", "quality": "good", "eligible_for_fundus_review": True}

            def ocr(self, attachment_id, page):
                self.calls += 1
                return {"name": "scan.pdf", "page": page, "page_count": 3,
                        "content": "眼压 18mmHg", "total_chars": 9, "truncated": False,
                        "next_page": None, "readable": True}

        fundus_run = repository.create_run(self.session_id, "skill-fundus", "fundus")
        fundus = FakeTools()
        payload = MessageRequest(client_message_id="skill-fundus", skill="fundus",
                                 attachment_ids=["att-1"], text="")
        first = service._skill_results(payload, [], fundus, fundus_run["run_id"])
        second = service._skill_results(payload, [], fundus, fundus_run["run_id"])
        self.assertEqual(fundus.calls, 1)
        self.assertEqual(first, second)
        steps = repository.list_steps(fundus_run["run_id"])
        self.assertEqual([step["step_key"] for step in steps], ["fundus:att-1"])

        ocr_run = repository.create_run(self.session_id, "skill-ocr", "ocr")
        ocr = FakeTools()
        attachments = [{"attachment_id": "att-1", "file_name": "report.pdf"}]
        ocr_payload = MessageRequest(client_message_id="skill-ocr", skill="ocr",
                                     attachment_ids=["att-1"], text="看第2页")
        service._skill_results(ocr_payload, attachments, ocr, ocr_run["run_id"])
        service._skill_results(ocr_payload, attachments, ocr, ocr_run["run_id"])
        self.assertEqual(ocr.calls, 1)
        ocr_steps = repository.list_steps(ocr_run["run_id"])
        self.assertEqual([step["step_key"] for step in ocr_steps], ["ocr:att-1:2"])

    def test_fundus_turn_records_run_and_returns_advice(self) -> None:
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), "white").save(buffer, "PNG")
        attachment = self.upload("eye.png", buffer.getvalue())
        self.model(lambda messages: AIMessage(content="已确认是单眼彩色眼底照，画质清晰。"))
        with patch.object(chat_tools.TurnTools, "inspect_image", return_value={
            "image_type": "fundus", "quality": "good", "quality_label": "图像清晰",
            "quality_issues": [], "eligible_for_fundus_review": True,
        }):
            data = self.send("fundus-1", text="眼底分析", skill="fundus",
                             attachment_ids=[attachment])
        self.assertIn("单眼彩色眼底照", data["assistant_message"]["text"])
        run = repository.get_run(self.session_id, "fundus-1")
        self.assertEqual(run["flow"], "fundus")
        self.assertEqual(run["status"], "done")
        steps = repository.list_steps(run["run_id"])
        self.assertEqual([step["step_key"] for step in steps], [f"fundus:{attachment}"])


if __name__ == "__main__":
    unittest.main()
