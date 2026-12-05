"""End-to-end regressions for the online conversation flow."""

import io
import json
import unittest
from base64 import b64decode
from unittest.mock import patch

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from PIL import Image
from pydantic import Field
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from test_chat_routes import ApiTestCase

from core import config, db
from modules.chat import agent, llm, repository, service, tools as chat_tools
from modules.chat.cancellation import signal_cancel
from modules.files import service as files_service
from modules.knowledge import patient_evidence
from test_files import docx_bytes, image_bytes, xlsx_bytes

ADVICE = (
    "紧急程度\n尽快就医\n\n"
    "现在做什么及最晚何时\n今天到眼科门诊\n\n"
    "可做的自护\n暂无适用的自护建议\n\n"
    "何时升级\n视力突然下降\n\n"
    "已知情况与缺项\n已知：眼睛干。缺项：是否戴隐形眼镜。"
)
QUESTION = "具体是什么感觉？痛吗？多久了？"


def call(name, **arguments):
    return AIMessage(content="", tool_calls=[{"name": name, "args": arguments, "id": name + "-call"}])


class ScriptedModel(BaseChatModel):
    """Inject provider messages and run the real Agent loop."""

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

    def turn(self, client_id, *, expect=200, session_id=None, **payload):
        """发一轮消息，返回解析后的事件列表。"""
        response = self.client.post(
            f"/api/patient/sessions/{session_id or self.session_id}/messages",
            headers={**self.headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": client_id, **payload},
        )
        self.assertEqual(response.status_code, expect, response.text)
        return [json.loads(line) for line in response.text.splitlines()]

    def reply(self, client_id, *, session_id=None, **payload):
        """发一轮消息，返回 (完整正文, done 数据)。"""
        events = self.turn(client_id, session_id=session_id, **payload)
        self.assertEqual(events[0]["type"], "start")
        self.assertEqual(events[-1]["type"], "done", events)
        text = "".join(event["text"] for event in events if event["type"] == "delta")
        return text, events[-1]["data"]

    def model(self, callback):
        model = ScriptedModel(scripted=callback)
        self.stack.enter_context(patch.object(service, "platform_client", return_value=llm.LLMClient("fake")))
        self.stack.enter_context(patch.object(llm.LLMClient, "_build_client", return_value=model))
        return model

    def upload(self, name, content, *, sid=None):
        path = f"/api/patient/sessions/{sid or self.session_id}/attachments"
        response = self.client.post(path, headers=self.headers, files={"files": (name, content)})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["attachments"][-1]["attachment_id"]

    # ------------------------------------------------------------------
    # 流式与保存
    # ------------------------------------------------------------------
    def test_chat_streams_text_and_saves_the_same_body(self):
        self.model(lambda messages: AIMessage(content="先休息十分钟，再看是否缓解。"))
        events = self.turn("chat-1", text="眼睛有点干")
        self.assertEqual([event["type"] for event in events],
                         ["start", "progress_delta", "delta", "done"])
        text, data = events[2]["text"], events[-1]["data"]
        self.assertEqual(text, "先休息十分钟，再看是否缓解。")
        self.assertEqual(data["assistant_message"]["text"], text)
        self.assertEqual(data["assistant_message"]["kind"], "conversation")
        self.assertNotIn("advice_pending", data["assistant_message"]["meta"])
        self.assertNotIn("analysis_progress", data["assistant_message"]["meta"])
        self.assertIsNone(data["assistant_message"]["card_id"])
        self.assertEqual(len(data["messages"]), 2)
        replay = self.turn("chat-1", text="眼睛有点干")
        self.assertEqual(replay, [events[0], events[2], events[-1]])

    def test_model_failure_ends_stream_without_assistant(self):
        for number, failure in enumerate((None, TimeoutError(), RuntimeError("private provider detail"))):
            with self.subTest(failure=type(failure).__name__):
                with patch.object(service, "platform_client", return_value=None, side_effect=failure):
                    events = self.turn(f"failed-{number}", text="我的问题", expect=200)
                self.assertEqual([event["type"] for event in events], ["start", "error"])
                self.assertNotIn("private provider detail", json.dumps(events, ensure_ascii=False))
        self.assertEqual(repository.list_messages(self.session_id), [])

    def test_failure_logs_type_without_provider_body(self):
        with patch.object(service, "platform_client", return_value=None,
                          side_effect=RuntimeError("private provider detail")):
            with self.assertLogs("modules.chat.service", level="WARNING") as logs:
                events = self.turn("failed-detail", text="我的问题", expect=200)
        logged = "\n".join(logs.output)
        self.assertIn("patient_generation_failed", logged)
        self.assertIn("error_type=RuntimeError", logged)
        self.assertNotIn("private provider detail", logged)
        self.assertEqual([event["type"] for event in events], ["start", "error"])
        self.assertNotIn("private provider detail", json.dumps(events, ensure_ascii=False))

    # ------------------------------------------------------------------
    # 建议模板与追问
    # ------------------------------------------------------------------
    def test_advice_template_is_marked_as_advice(self):
        self.model(lambda messages: AIMessage(content=ADVICE))
        text, data = self.reply("advice-1", text="眼睛有点干", want_advice=True)
        message = data["assistant_message"]
        self.assertEqual(message["kind"], "advice")
        self.assertEqual(message["meta"]["template"], "advice_v1")
        self.assertNotIn("advice_pending", message["meta"])
        self.assertEqual(text, ADVICE)
        self.assertEqual(len(message["text"].split("\n\n")), 5)

    def test_advice_without_typing_sends_its_own_text(self):
        seen = []

        def callback(messages):
            seen.append(json.loads(messages[-1].content)["message"])
            return AIMessage(content=ADVICE)

        self.model(callback)
        text, data = self.reply("advice-empty", want_advice=True)
        self.assertEqual(seen, ["给我一份建议"])
        self.assertEqual(data["user_message"]["text"], "给我一份建议")
        self.assertEqual(data["user_message"]["meta"]["input"]["want_advice"], True)
        self.assertEqual(data["assistant_message"]["kind"], "advice")
        self.assertEqual(text, ADVICE)

    def test_empty_input_without_advice_is_rejected(self):
        response = self.client.post(
            f"/api/patient/sessions/{self.session_id}/messages",
            headers={**self.headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": "empty-1"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "请输入问题或上传文件")
        self.assertEqual(repository.list_messages(self.session_id), [])

    def test_sparse_information_asks_then_continues_without_button(self):
        def callback(messages):
            turn = json.loads(messages[-1].content)
            return AIMessage(content=ADVICE if "有点痛" in turn["message"] else QUESTION)

        self.model(callback)
        text, data = self.reply("ask-1", text="眼睛不舒服", want_advice=True)
        self.assertEqual(text, QUESTION)
        self.assertEqual(data["assistant_message"]["kind"], "conversation")
        self.assertTrue(data["assistant_message"]["meta"]["advice_pending"])

        text, data = self.reply("ask-2", text="有点痛，两天了，右眼")
        self.assertEqual(data["assistant_message"]["kind"], "advice")
        self.assertEqual(text, ADVICE)
        self.assertEqual(len(data["messages"]), 4)

    def test_incomplete_template_is_treated_as_a_question(self):
        self.model(lambda messages: AIMessage(content="紧急程度\n尽快就医"))
        text, data = self.reply("partial-1", text="眼睛不舒服", want_advice=True)
        self.assertEqual(text, "紧急程度\n尽快就医")
        self.assertEqual(data["assistant_message"]["kind"], "conversation")
        self.assertTrue(data["assistant_message"]["meta"]["advice_pending"])

    def test_plain_chat_never_creates_advice(self):
        self.model(lambda messages: AIMessage(content="可以先观察，注意休息。"))
        _, data = self.reply("plain-1", text="眼睛有点干")
        self.assertEqual(data["assistant_message"]["kind"], "conversation")
        self.assertFalse(data["assistant_message"]["meta"].get("advice_pending"))

    # ------------------------------------------------------------------
    # 历史与工具
    # ------------------------------------------------------------------
    def test_history_carries_previous_turns(self):
        def callback(messages):
            self.assertIn("眼睛有点干", " ".join(str(message.content) for message in messages[:-1]))
            return AIMessage(content="那先注意休息。")

        self.model(lambda messages: AIMessage(content="先说结论。"))
        self.reply("history-1", text="眼睛有点干")
        self.model(callback)
        _, data = self.reply("history-2", text="那怎么办")
        self.assertEqual(data["assistant_message"]["text"], "那先注意休息。")

    def test_agent_can_search_education(self):
        def callback(messages):
            if isinstance(messages[-1], ToolMessage):
                self.assertIn("nei-dry-eye-features", messages[-1].content)
                return AIMessage(content="这是检索后的科普回答。")
            return call("search_education", query="检查")

        self.model(callback)
        original = "请解释「干眼」的症状"
        article = {"id": "nei-dry-eye-features", "title": "干眼科普", "section": "症状",
                   "text": "干眼科普", "url": "https://example.invalid/"}
        with patch.object(config, "RAG_ENABLED", True), patch.object(
            patient_evidence, "retrieve_patient_education", return_value=[article],
        ) as search:
            text, data = self.reply("search-1", text=original)
        self.assertEqual(text, "这是检索后的科普回答。")
        self.assertEqual(data["assistant_message"]["kind"], "conversation")
        search.assert_called_once_with(original, limit=8, raise_on_error=True)

    def test_suggest_reads_text_pdf_and_ordinary_chat_reads_image(self):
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
                return AIMessage(content=data["content"])
            turn = json.loads(messages[-1].content)
            self.assertEqual(turn["attached_files"], 1)
            if turn["selected_attachments"] == [pdf_id]:
                return call("read", attachment_id=pdf_id, page=1)
            self.assertEqual(turn["selected_attachments"], [image_id])
            return call("read_image", attachment_id=image_id)

        self.model(callback)
        with patch.object(llm.LLMClient, "vision", return_value="合成图片文字") as vision:
            _, pdf = self.reply("pdf", text="整理", want_advice=True, attachment_ids=[pdf_id])
            _, photo = self.reply("picture", text="这张图片是什么？", attachment_ids=[image_id])
            self.reply("only-attachment", attachment_ids=[image_id])
            self.assertEqual(vision.call_count, 2)
        self.assertEqual(pdf["assistant_message"]["text"], "Synthetic PDF value")
        self.assertEqual(photo["assistant_message"]["text"], "合成图片文字")
        self.assertEqual(photo["user_message"]["meta"]["attachment_ids"], [image_id])

    def test_ordinary_turn_uses_documents_and_scanned_pdf_then_reads_history(self):
        scan = io.BytesIO()
        with Image.new("RGB", (32, 32), "white") as cover, Image.new("RGB", (32, 32), "red") as second:
            cover.save(scan, format="PDF", save_all=True, append_images=[second])
        scan_id = self.upload("scan.pdf", scan.getvalue())
        doc_id = self.upload("checks.docx", docx_bytes())
        sheet_id = self.upload("checks.xlsx", xlsx_bytes())
        draft_id = self.upload("draft.txt", b"unsent private draft")
        known = {scan_id, doc_id, sheet_id}

        def callback(messages):
            if not isinstance(messages[-1], ToolMessage):
                turn = json.loads(messages[-1].content)
                self.assertEqual({item["attachment_id"] for item in turn["attachments"]}, known)
                if turn["message"] == "再看刚才的表格和隐藏草稿":
                    self.assertEqual({item["scope"] for item in turn["attachments"]}, {"history"})
                    self.assertEqual(turn["selected_attachments"], [])
                    return call("read", attachment_id=draft_id)
                self.assertEqual({item["scope"] for item in turn["attachments"]}, {"current"})
                return call("read", attachment_id=scan_id, page=2)
            tool_message = messages[-1]
            result = json.loads(tool_message.content)
            if "error" in result:
                self.assertEqual(result, {"error": "附件不存在"})
                return call("read", attachment_id=sheet_id)
            if result.get("needs_vision"):
                self.assertEqual(result["unreadable_pages"], [2])
                return call("read_image", attachment_id=scan_id, page=2, focus="眼压")
            if tool_message.name == "read_image":
                self.assertEqual(result["page"], 2)
                self.assertIn("右眼", result["content"])
                return call("read", attachment_id=doc_id)
            if result["name"] == "checks.docx":
                self.assertIn("| 右眼 | 16 mmHg |", result["content"])
                return call("read", attachment_id=sheet_id)
            self.assertEqual(result["sheets"], ["右眼", "左眼"])
            return AIMessage(content="表格与资料已读取。")

        self.model(callback)
        with patch.object(llm.LLMClient, "vision", return_value="右眼 16 mmHg") as vision:
            self.reply("read-mixed", text="请对照三份资料", attachment_ids=[scan_id, doc_id, sheet_id])
            _, history = self.reply("read-history", text="再看刚才的表格和隐藏草稿")
        vision.assert_called_once()
        self.assertTrue(history["assistant_message"]["meta"]["degraded"])

    def test_read_image_reuses_completed_focus_after_stop_and_limits_new_calls(self):
        image_id = self.upload("frames.gif", image_bytes("GIF", frames=2))
        client_id = "visual-stop-resume"
        inspected = []

        def callback(messages):
            if not isinstance(messages[-1], ToolMessage):
                if "run" in json.loads(messages[-1].content):
                    self.assertNotIn("Focus result", messages[-1].content)
                return call("read_image", attachment_id=image_id, focus=" first ")
            result = json.loads(messages[-1].content)
            if len(inspected) == 4:
                self.assertIn("上限", result["error"])
                return AIMessage(content="有一项图片内容超出本轮读取上限。")
            self.assertEqual(result["frame_count"], 2)
            self.assertEqual(result["frame_index"], 1)
            inspected.append(result["content"])
            return call("read_image", attachment_id=image_id, focus=f"focus {len(inspected)}")

        attempts = []

        def vision(prompt, image_url):
            attempts.append(prompt)
            if len(attempts) == 1:
                self.assertTrue(signal_cancel(self.session_id, client_id))
            return f"Focus result {len(attempts)}"

        self.model(callback)
        with patch.object(llm.LLMClient, "vision", side_effect=vision):
            stopped = self.turn(client_id, text="看看图片的五个位置", attachment_ids=[image_id])
            self.assertEqual(stopped[-1]["type"], "cancelled", stopped)
            self.assertEqual(repository.list_messages(self.session_id), [])
            _, result = self.reply(client_id, resume=True)
        self.assertEqual(len(attempts), 4)
        self.assertEqual(inspected, [f"Focus result {index}" for index in range(1, 5)])
        self.assertTrue(result["assistant_message"]["meta"]["degraded"])

    def test_agent_uses_ocr_for_image_and_scanned_pdf_page(self):
        image = io.BytesIO()
        Image.new("RGB", (32, 32), "red").save(image, format="PNG")
        image_id = self.upload("scan.png", image.getvalue())
        scan = io.BytesIO()
        with Image.new("RGB", (32, 32), "white") as cover, Image.new("RGB", (32, 32), "red") as second:
            cover.save(scan, format="PDF", save_all=True, append_images=[second])
        scan_id = self.upload("scan.pdf", scan.getvalue())

        def callback(messages):
            result, = json.loads(messages[-1].content)["skill_results"]
            self.assertTrue(result["readable"])
            self.assertEqual((result["page"], result["page_count"]),
                             (2, 2) if result["name"] == "scan.pdf" else (1, 1))
            return AIMessage(content=result["content"])

        model = self.model(callback)
        with patch.object(llm.LLMClient, "vision", return_value="合成检查资料") as vision:
            for turn_id, attachment_id, prompt in (
                ("ocr-image", image_id, "抄录检查单"), ("ocr-pdf", scan_id, "第 2 页"),
            ):
                text, _ = self.reply(turn_id, text=prompt, skill="ocr", attachment_ids=[attachment_id])
                self.assertEqual(text, "合成检查资料")
        self.assertNotIn("ocr", model.bindings)
        self.assertEqual(vision.call_count, 2)
        for vision_call in vision.call_args_list:
            prefix, encoded = vision_call.args[1].split(",", 1)
            self.assertEqual(prefix, "data:image/png;base64")
            with Image.open(io.BytesIO(b64decode(encoded))) as raster:
                red, green, blue = raster.convert("RGB").getpixel((16, 16))
                self.assertGreater(red, 220)
                self.assertLess(max(green, blue), 30)

    def test_ocr_rejects_foreign_attachment_and_out_of_range_page(self):
        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, format="PNG")
        foreign = self.upload("foreign.png", image.getvalue(), sid=self.create(self.headers))
        scan = io.BytesIO()
        Image.new("RGB", (20, 20)).save(scan, format="PDF")
        own = self.upload("scan.pdf", scan.getvalue())

        from modules.chat.tools import TurnTools
        from modules.files.repository import get_session

        owner = get_session(self.session_id)["user_id"]
        client = llm.LLMClient("fake")
        ocr = TurnTools(owner, self.session_id, client).ocr
        with patch.object(client, "vision") as vision:
            self.assertEqual(ocr(foreign), {"error": "附件不存在"})
            self.assertEqual(ocr(own, page=2),
                             {"error": "PDF 页码应在 1 至 1 之间"})
            vision.assert_not_called()

    def test_fundus_skill_checks_type_and_only_assesses_fundus_quality(self):
        from modules.chat.image_review import ASSESS_QUALITY, CLASSIFY_IMAGE

        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, format="PNG")
        attachment_id = self.upload("photo.png", image.getvalue())
        jpeg = io.BytesIO()
        Image.new("RGB", (20, 20)).save(jpeg, format="JPEG")
        jpeg_id = self.upload("photo.jpg", jpeg.getvalue())

        def callback(messages):
            turn = json.loads(messages[-1].content)
            result, = turn["skill_results"]
            return AIMessage(content=result.get("approved_reply") or json.dumps(result))

        model = self.model(callback)
        for quality, label, eligible in (
            ("good", "图像清晰", True), ("usable", "图像可用", True),
            ("reject", "画质不足", False), ("uncertain", "无法判断画质", None),
        ):
            with self.subTest(quality=quality):
                issues = ["blur"] if quality in {"usable", "reject"} else []
                response = json.dumps({"quality": quality, "issues": issues})
                with patch.object(llm.LLMClient, "vision", side_effect=["fundus", response]) as vision:
                    text, _ = self.reply(f"fundus-{quality}", text="看看图片", skill="fundus", attachment_ids=[attachment_id])
                result = json.loads(text)
                if eligible:
                    self.assertEqual(result, {"research_status": "unavailable"})
                else:
                    self.assertEqual(result["image_type"], "fundus")
                    self.assertEqual(result["quality"], quality)
                    self.assertEqual(result["quality_label"], label)
                    self.assertEqual(result["quality_issues"], ["模糊"] if issues else [])
                    self.assertIs(result["eligible_for_fundus_review"], eligible)
                self.assertEqual([entry.args[0] for entry in vision.call_args_list],
                                 [CLASSIFY_IMAGE, ASSESS_QUALITY])

        for label, image_type in (("text", "other"), ("other", "other"), ("uncertain", "uncertain")):
            with self.subTest(label=label):
                with patch.object(llm.LLMClient, "vision", return_value=label) as vision:
                    text, _ = self.reply(f"other-{label}", skill="fundus", attachment_ids=[jpeg_id])
                if label == "text":
                    self.assertIn("检查单或报告截图", text)
                else:
                    self.assertEqual(json.loads(text), {
                        "image_type": image_type,
                        "image_type_label": "暂无法确认是否为单眼彩色眼底照" if image_type == "uncertain"
                        else "确认不是单眼彩色眼底照",
                        "eligible_for_fundus_review": None if image_type == "uncertain" else False,
                    })
                vision.assert_called_once()
                self.assertEqual(vision.call_args.args[0], CLASSIFY_IMAGE)
                self.assertTrue(vision.call_args.args[1].startswith("data:image/jpeg;base64,"))
        self.assertNotIn("inspect_image", model.bindings)

    def test_malformed_fundus_quality_ends_turn_without_saving_a_result(self):
        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, format="PNG")
        attachment_id = self.upload("invalid-quality.png", image.getvalue())
        self.model(lambda messages: AIMessage(content="unexpected"))
        with patch.object(
            llm.LLMClient, "vision",
            side_effect=["fundus", '{"quality":"good","issues":[],"diagnosis":"provider-only"}'],
        ):
            events = self.turn("invalid-quality", text="看看图片", skill="fundus", attachment_ids=[attachment_id])
        self.assertEqual([event["type"] for event in events if event["type"] != "progress_delta"],
                         ["start", "error"])
        self.assertNotIn("provider-only", json.dumps(events))
        self.assertEqual(repository.list_messages(self.session_id), [])

    def test_nested_vision_output_is_excluded_from_chat_deltas_and_history(self):
        from modules.chat.image_review import CLASSIFY_IMAGE

        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, format="PNG")
        attachment_id = self.upload("photo.png", image.getvalue())
        reply = "本次眼底检查暂不可用。"

        def callback(messages):
            last = messages[-1]
            if isinstance(last.content, list):
                if last.content[0]["text"] == CLASSIFY_IMAGE:
                    return AIMessage(content="fundus")
                return AIMessage(content='{"quality":"good","issues":[]}')
            result, = json.loads(last.content)["skill_results"]
            self.assertEqual(result, {"research_status": "unavailable"})
            return AIMessage(content=reply)

        self.model(callback)
        streamed, data = self.reply("vision-stream", skill="fundus", attachment_ids=[attachment_id])
        self.assertEqual(streamed, reply)
        self.assertEqual(data["assistant_message"]["text"], reply)

    def test_image_inspection_keeps_foreign_and_non_photo_bytes_out_of_vision(self):
        from modules.chat.tools import TurnTools
        from modules.files.repository import get_session

        image = io.BytesIO()
        Image.new("RGB", (20, 20)).save(image, format="PNG")
        foreign = self.upload("foreign.png", image.getvalue(), sid=self.create(self.headers))
        photo = self.upload("large.png", image.getvalue())
        document = self.upload("report.txt", b"synthetic report")
        frames = io.BytesIO()
        with Image.new("RGB", (20, 20), "red") as first, Image.new("RGB", (20, 20), "blue") as second:
            first.save(frames, format="PNG", save_all=True, append_images=[second])
        animation = self.upload("animated.png", frames.getvalue())
        jpeg = io.BytesIO()
        Image.new("RGB", (20, 20)).save(jpeg, format="JPEG")
        owner = get_session(self.session_id)["user_id"]
        # Verify safety for corrupt originals that predate complete upload decoding.
        with db.transaction():
            truncated = files_service.store_attachment(
                files_service.Identity(user_id=owner, guest_hash=None), self.session_id,
                "truncated.jpg", jpeg.getvalue()[:-8], 1,
            ).attachment_id
        client = llm.LLMClient("fake")
        inspect_image = TurnTools(owner, self.session_id, client).inspect_image
        with patch.object(client, "vision") as vision:
            self.assertEqual(inspect_image(foreign), {"error": "附件不存在"})
            self.assertEqual(inspect_image(document),
                             {"error": "图片识别支持 JPEG 和 PNG 附件"})
            self.assertEqual(inspect_image(animation),
                             {"error": "请选择单帧图片"})
            self.assertEqual(inspect_image(truncated),
                             {"error": "图片损坏或不可读"})
            with patch("modules.files.service.MAX_PHOTO_PIXELS", 399):
                self.assertEqual(inspect_image(photo),
                                 {"error": "图片超过 2400 万像素"})
            vision.assert_not_called()

    def test_read_tool_cannot_access_another_session_or_account(self):
        other = self.create(self.headers)
        attachment = self.upload("private.txt", b"foreign-session", sid=other)
        denied = self.client.post(
            f"/api/patient/sessions/{self.session_id}/messages",
            headers={**self.headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": "foreign-id", "text": "读取", "attachment_ids": [attachment]},
        )
        self.assertEqual(denied.status_code, 404)

        def callback(messages):
            if isinstance(messages[-1], ToolMessage):
                self.assertEqual(json.loads(messages[-1].content), {"error": "附件不存在"})
                return AIMessage(content="附件不存在")
            return call("read", attachment_id=attachment)

        self.model(callback)
        own = self.upload("own.txt", b"own-session")
        text, data = self.reply("foreign-tool", text="读取另一个附件", want_advice=True, attachment_ids=[own])
        self.assertEqual(text, "附件不存在")
        self.assertNotIn("foreign-session", json.dumps(data, ensure_ascii=False))
        other_headers = self.login_headers("other-reader")
        self.assertEqual(self.client.get(f"/api/files/attachments/{attachment}",
                                         headers=other_headers).status_code, 404)

    def test_compare_readings_rejects_incompatible_rows(self):
        from modules.chat.tools import compare_readings

        first = {"eye": "left", "unit": "mmHg", "method": "fixture", "date": "2026-01-01", "value": "12"}
        second = {**first, "date": "2026-01-03", "value": "13"}
        self.assertEqual(compare_readings.invoke({"first": first, "second": second})["relation"], "后一次较高")
        self.assertFalse(compare_readings.invoke({
            "first": first, "second": {**second, "eye": "right"},
        })["comparable"])

    # ------------------------------------------------------------------
    # 输入与幂等
    # ------------------------------------------------------------------
    def test_input_is_limited_and_unknown_fields_are_rejected(self):
        # 单条输入上限 16,000 字符；这里用 16,800 字符验证拒绝，且回显不带原文。
        sensitive = "合成待保护文本" * 2400
        response = self.client.post(
            f"/api/patient/sessions/{self.session_id}/messages",
            headers={**self.headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": "oversize", "text": sensitive},
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(sensitive[:40], response.text)
        for extra in ({"material_text": "合成读数"}, {"answers": {"pain": "no"}}, {"flags": ["curtain"]}):
            with self.subTest(field=list(extra)):
                rejected = self.client.post(
                    f"/api/patient/sessions/{self.session_id}/messages",
                    headers={**self.headers, "Accept": "application/x-ndjson"},
                    json={"client_message_id": f"extra-{list(extra)[0]}", "text": "x", **extra},
                )
                self.assertEqual(rejected.status_code, 422)
        self.assertEqual(repository.list_messages(self.session_id), [])

    def test_same_client_message_id_reuses_saved_result(self):
        self.model(lambda messages: AIMessage(content="第一次的回复。"))
        first, data = self.reply("idem-1", text="眼睛干")
        second, repeated = self.reply("idem-1", text="眼睛干")
        self.assertEqual(second, first)
        self.assertEqual(repeated["assistant_message"], data["assistant_message"])
        conflict = self.turn("idem-1", text="换了内容")
        self.assertEqual([event["type"] for event in conflict], ["start", "error"])
        self.assertEqual(conflict[-1]["status"], 409)
        self.assertEqual(len(repository.list_messages(self.session_id)), 2)

    # ------------------------------------------------------------------
    # 摘要
    # ------------------------------------------------------------------
    def test_summary_copies_the_whole_advice_text(self):
        self.model(lambda messages: AIMessage(content=ADVICE))
        text, data = self.reply("saved", text="眼睛有点干", want_advice=True)
        advice_id = data["assistant_message"]["id"]
        url = f"/api/patient/sessions/{self.session_id}/summary?advice_message_id={advice_id}"
        response = self.client.post(url, headers={**self.headers, "Accept": "application/x-ndjson"})
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual([event["type"] for event in events], ["start", "summary", "done"])
        self.assertEqual(events[1]["data"]["advice_text"], text)
        repeated = self.client.post(url, headers={**self.headers, "Accept": "application/x-ndjson"})
        repeated_events = [json.loads(line) for line in repeated.text.splitlines()]
        self.assertEqual(repeated_events[-1]["data"]["summary_id"], events[-1]["data"]["summary_id"])
        self.assertEqual(events[1]["data"]["ai_generated"], True)

    def test_summary_rejects_plain_messages(self):
        self.model(lambda messages: AIMessage(content="普通回复。"))
        _, data = self.reply("plain", text="眼睛干")
        message_id = data["assistant_message"]["id"]
        response = self.client.post(
            f"/api/patient/sessions/{self.session_id}/summary?advice_message_id={message_id}",
            headers={**self.headers, "Accept": "application/x-ndjson"},
        )
        self.assertEqual(response.status_code, 404)

    # ------------------------------------------------------------------
    # 分级重试与降级
    # ------------------------------------------------------------------
    def test_read_only_tool_failure_degrades_without_failing_the_turn(self):
        def script(messages):
            if isinstance(messages[-1], ToolMessage):
                return AIMessage(content="这项资料暂未获取到，先用你已提供的信息回答。")
            return call("search_education", query="眼压")

        self.model(script)
        with patch.object(patient_evidence, "retrieve_patient_education", side_effect=TimeoutError("boom")), \
                patch.multiple(config, RAG_ENABLED=True, CHAT_RETRY_BACKOFF_SECONDS=0):
            events = self.turn("degraded-1", text="眼压高怎么办")
        progress = [event["text"] for event in events if event["type"] == "progress_delta"]
        self.assertEqual(progress, [
            "正在生成回复…\n",
            "正在检索眼健康科普资料。\n",
            "正在重试获取资料。\n",
            "部分资料暂不可用，将基于已有信息回答。\n",
        ])
        self.assertEqual([event["type"] for event in events[-2:]], ["delta", "done"])
        data = events[-1]["data"]
        self.assertEqual(events[-2]["text"], "这项资料暂未获取到，先用你已提供的信息回答。")
        self.assertTrue(data["assistant_message"]["meta"].get("degraded"))
        self.assertEqual(data["assistant_message"]["meta"]["analysis_progress"], "".join(progress[1:]))
        history = self.client.get(f"/api/patient/sessions/{self.session_id}", headers=self.headers).json()
        self.assertEqual(history["messages"][-1]["meta"]["analysis_progress"], "".join(progress[1:]))

    def test_argument_problem_is_answered_to_the_model_not_the_patient(self):
        seen: list[str] = []

        def script(messages):
            seen.append(messages[-1].content if isinstance(messages[-1], ToolMessage) else "")
            if isinstance(messages[-1], ToolMessage):
                return AIMessage(content="请补充具体检查日期。")
            return call("search_education", query="   ")

        self.model(script)
        text, data = self.reply("bad-args", text="帮我解释一下")
        self.assertEqual(text, "请补充具体检查日期。")
        self.assertTrue(any("参数不符合要求" in item for item in seen))
        self.assertFalse(data["assistant_message"]["meta"].get("degraded"))

    # ------------------------------------------------------------------
    # 中断接管
    # ------------------------------------------------------------------
    def test_stale_generating_turn_is_taken_over(self):
        self.model(lambda messages: AIMessage(content="接管后的回复。"))
        repository.start_turn(self.session_id, "stale-turn")
        with db.connect() as conn:
            conn.execute(
                "UPDATE care_turns SET updated_at = ? WHERE session_id = ? AND client_message_id = ?",
                (db.now() - config.CHAT_TURN_STALE_SECONDS - 60, self.session_id, "stale-turn"),
            )
        text, _ = self.reply("stale-turn", text="继续")
        self.assertEqual(text, "接管后的回复。")

    def test_active_generating_turn_still_conflicts(self):
        self.model(lambda messages: AIMessage(content="不应该生成。"))
        repository.start_turn(self.session_id, "active-turn")
        events = self.turn("active-turn", text="继续")
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual(events[-1]["status"], 409)
        self.assertEqual(repository.list_messages(self.session_id), [])


class AdvicePromptTests(unittest.TestCase):
    """追问轮的口径只写在提示词里：代码不解析回复内容，也数不出问了几个问题。"""

    def test_advice_prompt_asks_one_question_at_a_time(self):
        prompt = agent.system_prompt(True)
        self.assertIn("一次只问一个", prompt)
        self.assertIn("不要在一句话里塞多个问题", prompt)
        self.assertIn("不要输出五段模板", prompt)

    def test_advice_prompt_frames_the_turn_without_claiming_a_fresh_click(self):
        # 同一份提示词也用于追问后的续接轮，那轮用户并没有再点按钮。
        prompt = agent.system_prompt(True)
        self.assertTrue(prompt.startswith(agent.CHAT))
        self.assertIn("正在生成建议", prompt)
        self.assertNotIn("用户点了", prompt)

    def test_template_only_ships_with_advice_turns(self):
        self.assertIn("紧急程度", agent.system_prompt(True))
        plain = agent.system_prompt(False)
        for heading in agent.ADVICE_HEADINGS:
            self.assertNotIn(heading, plain)
