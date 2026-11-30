"""End-to-end regressions for authenticated online LangChain conversations."""

import io
import json
from unittest.mock import patch

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from PIL import Image
from pydantic import Field
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from test_chat_routes import ApiTestCase

from modules.chat import agent, llm, repository, service
from modules.chat.chat_rules import repository as rules
from modules.chat.chat_rules import service as evaluation
from modules.chat.schemas import AdviceReply

def call(name, **arguments):
    return AIMessage(content="", tool_calls=[{"name": name, "args": arguments, "id": name + "-call"}])


class ScriptedModel(BaseChatModel):
    """Inject provider messages and run the real Agent and ToolStrategy."""

    scripted: object
    bindings: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "scripted-conversation"

    def bind_tools(self, tools, **kwargs):
        self.bindings[:] = [getattr(tool, "name", getattr(tool, "__name__", str(tool))) for tool in tools]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=self.scripted(messages))])


class DialogueTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.headers = self.login_headers()
        self.session_id = self.create(self.headers)

    def create(self, headers):
        response = self.client.post("/api/patient/sessions", headers=headers, json={})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["session"]["session_id"]

    def send(self, client_id, *, stream=False, **payload):
        headers = {**self.headers, **({"Accept": "application/x-ndjson"} if stream else {})}
        return self.client.post(f"/api/patient/sessions/{self.session_id}/messages", headers=headers,
                                json={"client_message_id": client_id, **payload})

    def model(self, callback):
        model = ScriptedModel(scripted=callback)
        self.stack.enter_context(patch.object(service, "platform_client", return_value=llm.LLMClient("fake")))
        self.stack.enter_context(patch.object(llm.LLMClient, "_build_client", return_value=model))
        return model

    def advice_model(self, *, omit=None, replace_value=None, symptoms=""):
        def callback(messages):
            if not isinstance(messages[-1], ToolMessage):
                return call("evaluate", symptoms=symptoms)
            values = json.loads(messages[-1].content)
            result = {key: values[key] for key in agent.ADVICE_FIELDS}
            result["known_and_missing"] = "当前情况已整理。"
            if values["missing"]:
                result["known_and_missing"] += values["missing"][0]["question"]
            if omit:
                result.pop(omit)
            if replace_value:
                result.update(replace_value)
            return call("AdviceReply", **result)

        return self.model(callback)

    def upload(self, name, content, *, sid=None):
        path = f"/api/patient/sessions/{sid or self.session_id}/attachments"
        response = self.client.post(path, headers=self.headers, files={"files": (name, content)})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["attachments"][-1]["attachment_id"]

    def test_model_failure_ends_json_and_ndjson_without_assistant(self):
        for number, failure in enumerate((None, TimeoutError(), RuntimeError("private provider detail"))):
            for advice in (False, True):
                for stream in (False, True):
                    with self.subTest(failure=type(failure).__name__, advice=advice, stream=stream):
                        with patch.object(service, "platform_client", return_value=None, side_effect=failure):
                            reply = self.send(f"failed-{number}-{advice}-{stream}", stream=stream,
                                              text="我的问题", finish_assessment=advice)
                        if stream:
                            events = [json.loads(line) for line in reply.text.splitlines()]
                            self.assertEqual([event["type"] for event in events], ["start", "error"])
                        else:
                            self.assertEqual(reply.status_code, 503)
                        self.assertNotIn("private provider detail", reply.text)
        self.assertEqual(repository.list_messages(self.session_id), [])
        self.assertEqual(rules.list_decisions(self.session_id), [])

    def test_emergency_replies_via_online_agent(self):
        with patch.object(service, "platform_client", return_value=None):
            self.assertEqual(self.send("offline", flags=["curtain"]).status_code, 503)
        self.advice_model()
        result = self.send("online", flags=["curtain"])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["decision"]["level"], "emergency")
        self.assertEqual(result.json()["assistant_message"]["kind"], "advice")

    def test_agent_can_use_history_short_answers_and_search(self):
        def callback(messages):
            if isinstance(messages[-1], ToolMessage):
                self.assertIn("fixture", messages[-1].content)
                return call("ChatReply", text="这是检索后的科普回答。")
            turn = json.loads(messages[-1].content)
            question = "什么时候开始的？"
            if turn["message"] == "昨天":
                self.assertIn(question, turn["referenced_message"])
                self.assertTrue(any(question in str(message.content) for message in messages[:-1]))
                return call("ChatReply", text="我明白了。")
            if turn["message"] == "请解释一个术语":
                return call("search_education", query="检查")
            return call("ChatReply", text=question, question=question, symptoms=turn["message"])

        self.model(callback)
        first = self.send("first", text="眼睛不舒服").json()["assistant_message"]
        self.assertEqual(first["meta"]["chat_question"]["question"], "什么时候开始的？")
        self.assertEqual(self.send("short", text="昨天", reply_to=first["id"]).status_code, 200)
        with patch("modules.chat.tools.retrieve_patient_education", return_value=[{"id": "fixture"}]) as search:
            education = self.send("search", text="请解释一个术语")
        self.assertEqual(education.status_code, 200, education.text)
        search.assert_called_once_with("检查")
        self.assertEqual(education.json()["assistant_message"]["kind"], "conversation")
        self.assertIsNone(rules.latest_card(self.session_id))

    def test_advice_is_one_five_section_stream_and_idempotent(self):
        self.advice_model(symptoms="眼睛有点干")
        reply = self.send("advice", stream=True, text="眼睛有点干", finish_assessment=True)
        events = [json.loads(line) for line in reply.text.splitlines()]
        self.assertEqual([item["type"] for item in events if item["type"] != "progress"],
                         ["start", "delta", "done"])
        result = events[-1]["data"]
        message = result["assistant_message"]
        self.assertEqual(list(message["meta"]["advice"]), list(AdviceReply.model_fields))
        self.assertEqual(len(message["text"].split("\n\n")), 5)
        self.assertIn("已知情况与缺项", message["text"])
        self.assertTrue(result["questions"])
        self.assertEqual(message["meta"]["advice"]["self_care"], [])
        self.assertEqual(self.send("advice", text="眼睛有点干", finish_assessment=True).json(), result)
        self.assertEqual(self.send("advice", text="其他内容", finish_assessment=True).status_code, 409)
        self.assertEqual(len(repository.list_messages(self.session_id)), 2)
        self.assertEqual(len(rules.list_decisions(self.session_id)), 1)

    def test_invalid_or_changed_advice_never_saved(self):
        self.advice_model(omit="escalation")
        self.assertEqual(self.send("missing", finish_assessment=True).status_code, 503)
        self.advice_model(replace_value={"next_steps": "模型自拟时限"})
        self.assertEqual(self.send("changed", finish_assessment=True).status_code, 503)
        self.assertEqual(repository.list_messages(self.session_id), [])
        self.assertEqual(rules.list_decisions(self.session_id), [])

    def test_history_and_summary_use_saved_advice(self):
        self.advice_model()
        saved = self.send("saved", finish_assessment=True).json()["assistant_message"]
        url = f"/api/patient/sessions/{self.session_id}"
        with patch.object(service, "platform_client", side_effect=AssertionError("读取不可重新生成")):
            restored = self.client.get(url, headers=self.headers).json()["messages"][-1]
            snapshot = self.client.post(f"{url}/summary?advice_message_id={saved['id']}",
                                        headers=self.headers)
            repeated = self.client.post(f"{url}/summary?advice_message_id={saved['id']}",
                                        headers=self.headers)
        self.assertEqual(restored, saved)
        self.assertEqual(snapshot.status_code, 200, snapshot.text)
        self.assertEqual(snapshot.json(), repeated.json())
        self.assertEqual(snapshot.json()["summary"]["advice_text"], saved["text"])

    def test_read_pdf_and_image_via_the_same_tool(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 10 10 Td (Synthetic PDF value) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
        document = io.BytesIO()
        writer.write(document)
        pdf_id = self.upload("fixture.pdf", document.getvalue())
        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, format="PNG")
        image_id = self.upload("fixture.png", image.getvalue())

        def callback(messages):
            if isinstance(messages[-1], ToolMessage):
                data = json.loads(messages[-1].content)
                self.assertTrue(data["readable"])
                return call("ChatReply", text=data["content"])
            turn = json.loads(messages[-1].content)
            return call("read", attachment_id=turn["selected_attachments"][0])

        self.model(callback)
        with patch.object(llm.LLMClient, "read_image", return_value="合成图片值") as vision:
            pdf = self.send("pdf", text="整理", attachment_ids=[pdf_id])
            photo = self.send("picture", text="整理", attachment_ids=[image_id])
        self.assertEqual(pdf.status_code, 200, pdf.text)
        self.assertEqual(photo.status_code, 200, photo.text)
        self.assertEqual(pdf.json()["assistant_message"]["text"], "Synthetic PDF value")
        self.assertEqual(photo.json()["assistant_message"]["text"], "合成图片值")
        self.assertTrue(vision.call_args.args[0].startswith("data:image/png;base64,"))

    def test_read_tool_cannot_access_another_session_or_account(self):
        other = self.create(self.headers)
        attachment = self.upload("private.txt", b"foreign-session", sid=other)
        denied = self.send("foreign-id", text="读取", attachment_ids=[attachment])
        self.assertEqual(denied.status_code, 404)

        def callback(messages):
            if isinstance(messages[-1], ToolMessage):
                self.assertEqual(json.loads(messages[-1].content), {"error": "附件不存在"})
                return call("ChatReply", text="附件不存在")
            return call("read", attachment_id=attachment)

        self.model(callback)
        reply = self.send("foreign-tool", text="读取另一个附件")
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertNotIn("foreign-session", reply.text)
        other_headers = self.login_headers("other-reader")
        self.assertEqual(self.client.get(f"/api/files/attachments/{attachment}",
                                         headers=other_headers).status_code, 404)

    def test_unreadable_image_requests_clarification_and_incompatible_readings_fail(self):
        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, format="PNG")
        attachment = self.upload("blank.png", image.getvalue())

        def callback(messages):
            if not isinstance(messages[-1], ToolMessage):
                return call("read", attachment_id=attachment)
            data = json.loads(messages[-1].content)
            self.assertFalse(data["readable"])
            return call("ChatReply", text="图片里的项目看不清，请重新上传。")

        self.model(callback)
        with patch.object(llm.LLMClient, "read_image", return_value=""):
            reply = self.send("unreadable", text="整理图片", attachment_ids=[attachment])
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertIn("看不清", reply.json()["assistant_message"]["text"])

        from modules.chat.tools import compare_readings

        first = {"eye": "left", "unit": "mmHg", "method": "fixture", "date": "2026-01-01", "value": "12"}
        second = {**first, "date": "2026-01-03", "value": "13"}
        self.assertEqual(compare_readings.invoke({"first": first, "second": second})["relation"], "后一次较高")
        self.assertFalse(compare_readings.invoke({
            "first": first, "second": {**second, "eye": "right"},
        })["comparable"])

    def test_input_is_limited_and_pasted_reports_are_rejected(self):
        sensitive = "合成待保护文本" * 800
        failed = self.send("oversize", text=sensitive)
        self.assertEqual(failed.status_code, 422)
        self.assertNotIn(sensitive[:40], failed.text)
        rejected = self.send("paste", material_text="合成读数")
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(repository.list_messages(self.session_id), [])

    def test_evaluation_keeps_highest_level(self):
        self.advice_model()
        first = self.send("emergency", flags=["curtain"]).json()["decision"]
        current = evaluation.evaluate(self.session_id, "眼不痛", {"pain": "no"}, [])
        self.assertEqual((first["level"], current["level"]), ("emergency", "emergency"))
