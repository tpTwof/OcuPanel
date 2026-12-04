"""Exercise visual-tool recovery and safety through the authenticated NDJSON route."""

import json
from unittest.mock import patch

from langchain_core.messages import AIMessage

from backend.tools.chat_eval.runner import attachment_bytes
from test_chat_dialogue import ScriptedModel
from test_chat_routes import ApiTestCase
from modules.chat import llm, repository, service


class VisualRecoveryIntegrationTests(ApiTestCase):
    def create_attachment(self):
        headers = self.login_headers()
        response = self.client.post("/api/patient/sessions", headers=headers, json={})
        self.assertEqual(response.status_code, 201, response.text)
        session_id = response.json()["session"]["session_id"]
        path = f"/api/patient/sessions/{session_id}"
        shape = {"name": "shapes.png", "shapes": True}
        upload = self.client.post(f"{path}/attachments", headers=headers,
                                  files={"files": (shape["name"], attachment_bytes(shape))})
        self.assertEqual(upload.status_code, 201, upload.text)
        return headers, session_id, path, upload.json()["attachments"][0]["attachment_id"]

    def send(self, headers, path, **payload):
        response = self.client.post(f"{path}/messages", headers=headers,
                                    json={"client_message_id": "visual-1", **payload})
        self.assertEqual(response.status_code, 200, response.text)
        return [json.loads(line) for line in response.text.splitlines()]

    def test_fundus_recovers_after_reply_failure_without_repaying_vision(self):
        headers, session_id, path, attachment_id = self.create_attachment()
        original_text = "确认类型" + "合成提示" * 900  # Greater than the historical 8 KiB state limit.
        model_requests = []

        def scripted(messages):
            model_requests.append(json.loads(messages[-1].content))
            if len(model_requests) == 1:
                raise TimeoutError("simulated reply failure after image classification")
            return AIMessage(content="确认不是单眼彩色眼底照。")

        client = llm.LLMClient("test-key")
        model = ScriptedModel(scripted=scripted)
        with patch.object(service, "platform_client", return_value=client), patch.object(
            client, "_build_client", return_value=model,
        ), patch.object(client, "vision", return_value="other") as vision:
            first = self.send(headers, path, text=original_text, skill="fundus", attachment_ids=[attachment_id])
            self.assertEqual([event["type"] for event in first], ["start", "progress_delta", "error"])
            self.assertEqual(repository.list_messages(session_id), [])
            self.assertEqual(vision.call_count, 1)
            run = repository.get_run(session_id, "visual-1")
            self.assertEqual(len(repository.list_steps(run["run_id"])), 1)

            resumed = self.send(headers, path, resume=True)
            replayed = self.send(headers, path, resume=True)
            self.assertEqual(vision.call_count, 1)
            self.assertEqual(len(model_requests), 2)
            self.assertEqual(model_requests[0]["skill_results"], model_requests[1]["skill_results"])
            self.assertNotIn("message", model_requests[1])
            self.assertEqual(resumed[-1]["type"], "done")
            self.assertEqual(resumed[-1]["data"]["user_message"]["text"], original_text)
            self.assertEqual(replayed[-1]["data"], resumed[-1]["data"])
            self.assertEqual(len(repository.list_messages(session_id)), 2)

    def test_visual_failure_emits_error_without_saving_an_assistant_conclusion(self):
        headers, session_id, path, attachment_id = self.create_attachment()
        client = llm.LLMClient("test-key")
        with patch.object(service, "platform_client", return_value=client), patch.object(
            client, "vision", side_effect=llm.LLMUnavailable("simulated visual failure"),
        ), patch.object(client, "stream_reply") as reply:
            events = self.send(headers, path, text="确认类型", skill="fundus", attachment_ids=[attachment_id])
        self.assertEqual([event["type"] for event in events], ["start", "progress_delta", "error"])
        self.assertEqual(events[-1]["status"], 503)
        reply.assert_not_called()
        self.assertEqual(repository.list_messages(session_id), [])
        run = repository.get_run(session_id, "visual-1")
        self.assertEqual(repository.list_steps(run["run_id"]), [])
