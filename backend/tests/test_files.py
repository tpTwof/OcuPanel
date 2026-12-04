"""文件与附件：限制、归属、删除清理、确认前不入模型、占位识别。"""

from __future__ import annotations

import io
from contextlib import ExitStack
from datetime import date, timedelta
from unittest import TestCase

from fastapi.testclient import TestClient
from fpdf import FPDF
from PIL import Image

from core import db
from main import app
from modules.files import repository, service
from modules.chat import repository as care_repository
from support import make_user, temp_database

PREFIX = "/api/files"
FORBIDDEN_KEYS = {"level", "decision", "card", "window", "tier", "paid", "vip", "diagnosis"}


def pdf_bytes(pages: int = 1) -> bytes:
    pdf = FPDF()
    for _ in range(pages):
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.cell(40, 10, "visit note")
    raw = pdf.output()
    return bytes(raw) if isinstance(raw, (bytes, bytearray)) else raw.encode("latin-1")


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def keys_of(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from keys_of(child)
    elif isinstance(value, list):
        for child in value:
            yield from keys_of(child)


class FilesTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(temp_database())
        with db.connect() as conn:
            repository.init_schema(conn)
        self.first = make_user("file-first")
        self.second = make_user("file-second")
        self.headers = {"Authorization": f"Bearer {self.first['token']}"}
        self.other = {"Authorization": f"Bearer {self.second['token']}"}
        self.guest = {"X-Patient-Key": "guest-key-one"}
        self.user_session = care_repository.create_session(
            user_id=self.first["user"]["id"], guest_key=None, conversation_id=None, title="账号会话"
        )["session_id"]
        self.other_session = care_repository.create_session(
            user_id=self.second["user"]["id"], guest_key=None, conversation_id=None, title="他人会话"
        )["session_id"]
        self.guest_session = care_repository.create_session(
            user_id=None, guest_key="guest-key-one", conversation_id=None, title="匿名会话"
        )["session_id"]
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def upload(self, session_id: str | None = None, headers: dict | None = None, data: bytes | None = None,
               filename: str = "visit-note.pdf"):
        return self.client.post(f"{PREFIX}/attachments", headers=self.headers if headers is None else headers,
                                data={"session_id": session_id or self.user_session},
                                files={"file": (filename, data if data is not None else pdf_bytes(),
                                                "application/pdf")})

    def identity(self, user=True):
        if user:
            return service.Identity(user_id=self.first["user"]["id"], guest_hash=None)
        return service.Identity(user_id=None, guest_hash=service.guest_hash("guest-key-one"))

    def test_chat_batch_is_atomic_private_and_restored(self):
        session_url = f"/api/patient/sessions/{self.user_session}"
        upload_url = f"{session_url}/attachments"
        batch = [("files", ("notes.txt", b"visit notes")), ("files", ("photo.png", png_bytes()))]
        self.assertEqual(self.client.post(upload_url, headers=self.other, files=batch).status_code, 404)
        self.assertEqual(self.client.post(upload_url, headers=self.guest, files=batch).status_code, 401)
        invalid = [*batch, ("files", ("broken.docx", b"broken"))]
        self.assertEqual(self.client.post(upload_url, headers=self.headers, files=invalid).status_code, 422)
        self.assertEqual(repository.list_session_attachments(self.user_session), [])
        response = self.client.post(upload_url, headers=self.headers, files=batch)
        self.assertEqual(response.status_code, 201, response.text)
        saved = response.json()["attachments"]
        self.assertEqual([item["file_name"] for item in saved], ["notes.txt", "photo.png"])
        restored = self.client.get(session_url, headers=self.headers).json()
        self.assertEqual(restored["attachments"], saved)
        self.assertEqual(restored["messages"], [])

    def test_upload_and_placeholder_result(self):
        response = self.upload()
        self.assertEqual(response.status_code, 202)
        body = response.json()
        self.assertEqual(body["status"], "processing")
        self.assertEqual(body["page_count"], 1)
        self.assertIsNone(body["extracted_at"])
        self.assertIn("机器识别，需人工核对", body["notice"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        result = self.client.get(f"{PREFIX}/attachments/{body['attachment_id']}", headers=self.headers)
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertEqual(data["status"], "needs_confirmation")
        self.assertEqual(data["attempt"], 1)
        self.assertEqual(data["pages"][0]["original_text"], "")
        self.assertIsNone(data["pages"][0]["recognized_text"])
        self.assertTrue(data["pages"][0]["needs_review"])
        self.assertEqual(service.RECOGNIZER_STATUS, "pending_review")
        self.assertEqual(service.model_input_lines(self.identity(), body["attachment_id"]), [])
        self.assertTrue(FORBIDDEN_KEYS.isdisjoint(keys_of(data)))

    def test_content_serves_bytes_only_to_the_owner(self):
        body = self.upload().json()
        url = f"{PREFIX}/attachments/{body['attachment_id']}/content"
        response = self.client.get(url, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get(url, headers=self.other).status_code, 404)
        self.assertEqual(self.client.get(url, headers=self.guest).status_code, 401)
        self.assertEqual(
            self.client.get(f"{PREFIX}/attachments/nope/content", headers=self.headers).status_code, 404
        )

    def test_image_content_keeps_its_media_type(self):
        picture = png_bytes()
        body = self.upload(data=picture, filename="scan.png").json()
        response = self.client.get(f"{PREFIX}/attachments/{body['attachment_id']}/content",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.content, picture)

    def test_limits_and_credentials(self):
        self.assertEqual(self.upload(data=b"x" * (10 * 1024 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.upload(data=pdf_bytes(31)).status_code, 413)
        self.assertEqual(self.upload(data=b"plain text", filename="note.txt").status_code, 415)
        self.assertEqual(self.upload(data=b"%PDF-1.4 broken").status_code, 422)
        self.assertEqual(self.upload(data=png_bytes(), filename="scan.png").status_code, 202)
        both = dict(self.headers, **self.guest)
        self.assertEqual(self.upload(headers=both).status_code, 422)
        self.assertEqual(self.upload(headers={}).status_code, 401)
        self.assertEqual(self.upload(headers={"Authorization": "Bearer invalid"}).status_code, 401)

    def test_object_ownership_always_404(self):
        own = self.upload().json()["attachment_id"]
        url = f"{PREFIX}/attachments/{own}"
        self.assertEqual(self.client.get(url, headers=self.other).status_code, 404)
        self.assertEqual(self.client.get(url, headers=self.guest).status_code, 401)
        self.assertEqual(self.client.delete(url, headers=self.other).status_code, 404)
        self.assertEqual(self.client.get(f"{PREFIX}/attachments/nope", headers=self.headers).status_code, 404)
        guest_att = service.upload(self.identity(user=False), self.guest_session,
                                   "old-note.pdf", pdf_bytes()).attachment_id
        self.assertEqual(
            self.client.get(f"{PREFIX}/attachments/{guest_att}", headers=self.headers).status_code, 404
        )
        self.assertEqual(self.upload(session_id=self.guest_session).status_code, 404)
        self.assertEqual(self.upload(session_id=self.other_session).status_code, 404)
        self.assertEqual(
            self.upload(session_id=self.guest_session, headers=self.guest).status_code, 401
        )

    def test_confirm_is_the_only_model_input_gate(self):
        aid = self.upload().json()["attachment_id"]
        self.assertEqual(service.model_input_lines(self.identity(), aid), [])
        confirmed = self.client.post(f"{PREFIX}/attachments/{aid}/confirm", headers=self.headers, json={
            "client_token": "confirm-token-0001",
            "lines": [{"page": 1, "line": 1, "confirmed_text": "携带原检查单"}],
        })
        self.assertEqual(confirmed.status_code, 200)
        body = confirmed.json()
        self.assertEqual(body["status"], "ready")
        self.assertEqual(body["confirmed_lines"][0]["original_text"], "")
        self.assertEqual(body["confirmed_lines"][0]["confirmed_text"], "携带原检查单")
        rows = service.model_input_lines(self.identity(), aid)
        self.assertEqual([row["confirmed_text"] for row in rows], ["携带原检查单"])
        repeat = self.client.post(f"{PREFIX}/attachments/{aid}/confirm", headers=self.headers, json={
            "client_token": "confirm-token-0001",
            "lines": [{"page": 1, "line": 1, "confirmed_text": "携带原检查单"}],
        })
        self.assertEqual(repeat.status_code, 200)
        conflict = self.client.post(f"{PREFIX}/attachments/{aid}/confirm", headers=self.headers, json={
            "client_token": "confirm-token-0001",
            "lines": [{"page": 1, "line": 1, "confirmed_text": "不同内容"}],
        })
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(
            self.client.post(f"{PREFIX}/attachments/{aid}/confirm", headers=self.headers, json={
                "lines": [{"page": 9, "line": 1, "confirmed_text": "不存在"}],
            }).status_code, 422
        )
        self.assertEqual(
            self.client.post(f"{PREFIX}/attachments/{aid}/retry", headers=self.headers,
                             json={"mode": "ocr"}).status_code, 409
        )
        self.assertTrue(FORBIDDEN_KEYS.isdisjoint(keys_of(body)))

    def test_retry_keeps_original_and_unconfirmed_lines_out_of_model(self):
        aid = self.upload().json()["attachment_id"]
        retried = self.client.post(f"{PREFIX}/attachments/{aid}/retry", headers=self.headers,
                                   json={"mode": "ocr"})
        self.assertEqual(retried.status_code, 202)
        self.assertEqual(retried.json()["attempt"], 2)
        self.assertTrue(retried.json()["original_preserved"])
        result = self.client.get(f"{PREFIX}/attachments/{aid}", headers=self.headers).json()
        self.assertEqual(result["attempt"], 2)
        self.assertEqual(result["pages"][0]["original_text"], "")
        self.assertEqual(service.model_input_lines(self.identity(), aid), [])

    def test_delete_and_expiry_clear_everything(self):
        aid = self.upload().json()["attachment_id"]
        self.client.post(f"{PREFIX}/attachments/{aid}/confirm", headers=self.headers, json={
            "lines": [{"page": 1, "line": 1, "confirmed_text": "确认文字"}],
        })
        deleted = self.client.delete(f"{PREFIX}/attachments/{aid}", headers=self.headers)
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(deleted.content, b"")
        self.assertEqual(self.client.get(f"{PREFIX}/attachments/{aid}", headers=self.headers).status_code, 404)
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM file_confirmations").fetchone()["n"], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM file_attachments").fetchone()["n"], 0)

        expired = self.upload().json()["attachment_id"]
        past = (date.today() - timedelta(days=1)).isoformat()
        with db.connect() as conn:
            conn.execute("UPDATE file_attachments SET retention_until = ? WHERE attachment_id = ?", (past, expired))
        self.assertEqual(service.purge_expired(), 1)
        self.assertEqual(self.client.get(f"{PREFIX}/attachments/{expired}", headers=self.headers).status_code, 404)

    def test_oversized_photo_pixels_rejected_on_both_upload_paths_and_historical_readable(self):
        # 5000 x 5000 = 25,000,000 > 24,000,000；纯色 PNG/JPEG 体积远小于 10 MiB，可稳定触发像素上限。
        png_buf = io.BytesIO()
        Image.new("L", (5000, 5000), 255).save(png_buf, format="PNG")
        oversized_png = png_buf.getvalue()
        self.assertLess(len(oversized_png), service.MAX_BYTES)

        jpg_buf = io.BytesIO()
        Image.new("RGB", (5000, 5000), "white").save(jpg_buf, format="JPEG")
        oversized_jpg = jpg_buf.getvalue()
        self.assertLess(len(oversized_jpg), service.MAX_BYTES)

        for filename, data in (("huge.png", oversized_png), ("huge.jpg", oversized_jpg)):
            # 1) 单件上传入口返回 413 且不落库
            single = self.upload(data=data, filename=filename)
            self.assertEqual(single.status_code, 413)
            self.assertIn("2400 万像素", single.json()["detail"])
            self.assertEqual(repository.list_session_attachments(self.user_session), [])

            # 2) 聊天批量上传入口返回 413 且整批原子回滚不落库
            batch = [("files", ("notes.txt", b"visit notes")), ("files", (filename, data))]
            chat_res = self.client.post(
                f"/api/patient/sessions/{self.user_session}/attachments",
                headers=self.headers,
                files=batch,
            )
            self.assertEqual(chat_res.status_code, 413)
            self.assertIn("2400 万像素", chat_res.json()["detail"])
            self.assertEqual(repository.list_session_attachments(self.user_session), [])

        # 3) 合规图片与损坏图片维持既有行为
        ok = self.upload(data=png_bytes(), filename="ok.png")
        self.assertEqual(ok.status_code, 202)
        broken = self.upload(data=b"\x89PNG\r\n\x1a\ncorrupt", filename="broken.png")
        self.assertEqual(broken.status_code, 422)

        # 4) 历史已入库的超限附件仍可按原内容读取
        with db.transaction():
            stored = service.store_attachment(self.identity(True), self.user_session, "legacy.png", oversized_png, 1)
        content = self.client.get(f"{PREFIX}/attachments/{stored.attachment_id}/content", headers=self.headers)
        self.assertEqual(content.status_code, 200)
        self.assertEqual(content.content, oversized_png)
