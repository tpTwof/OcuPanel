"""文件与附件：限制、归属、删除清理、确认前不入模型、占位识别。"""

from __future__ import annotations

import io
from contextlib import ExitStack
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi.testclient import TestClient
from fpdf import FPDF
from PIL import Image
from pypdf import PdfWriter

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


def office_bytes(parts: dict[str, str]) -> bytes:
    output = io.BytesIO()
    with ZipFile(output, mode="w", compression=ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        for name, content in parts.items():
            package.writestr(name, content)
    return output.getvalue()


def docx_bytes() -> bytes:
    return office_bytes({"word/document.xml": """
      <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body><w:p><w:r><w:t>检查结果</w:t></w:r></w:p>
          <w:tbl><w:tr>
            <w:tc><w:p><w:r><w:t>右眼</w:t></w:r></w:p></w:tc>
            <w:tc><w:p><w:r><w:t>16 mmHg</w:t></w:r></w:p></w:tc>
          </w:tr></w:tbl>
        </w:body>
      </w:document>
    """})


def xlsx_bytes() -> bytes:
    return office_bytes({
        "xl/workbook.xml": """<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
          <sheets><sheet name="右眼" r:id="one"/><sheet name="左眼" r:id="two"/></sheets>
        </workbook>""",
        "xl/_rels/workbook.xml.rels": """<Relationships>
          <Relationship Id="one" Target="worksheets/sheet2.xml"/>
          <Relationship Id="two" Target="/xl/worksheets/sheet1.xml"/>
        </Relationships>""",
        "xl/sharedStrings.xml": "<sst><si><t>眼压</t></si></sst>",
        "xl/worksheets/sheet1.xml": """<worksheet><sheetData><row r="3">
          <c r="A3" t="inlineStr"><is><t>复查</t></is></c><c r="C3"><v>18</v></c>
        </row></sheetData></worksheet>""",
        "xl/worksheets/sheet2.xml": """<worksheet><sheetData><row r="1">
          <c r="A1" t="s"><v>0</v></c><c r="B1"><v>16</v></c>
        </row></sheetData></worksheet>""",
    })


def pptx_bytes() -> bytes:
    return office_bytes({
        "ppt/presentation.xml": """<presentation xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
          <sldIdLst><sldId r:id="slide"/></sldIdLst>
        </presentation>""",
        "ppt/_rels/presentation.xml.rels": """<Relationships>
          <Relationship Id="slide" Target="slides/slide1.xml"/>
        </Relationships>""",
        "ppt/slides/slide1.xml": "<sld><p><r><t>复诊随访</t></r></p></sld>",
    })


def image_bytes(image_format: str, *, frames: int = 1, size: tuple[int, int] = (8, 8)) -> bytes:
    buffer = io.BytesIO()
    with Image.new("RGB", size, "red") as first, Image.new("RGB", size, "blue") as second:
        if frames > 1:
            first.save(buffer, format=image_format, save_all=True, append_images=[second])
        else:
            first.save(buffer, format=image_format)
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

    def batch(self, attachments):
        return self.client.post(f"/api/patient/sessions/{self.user_session}/attachments",
                                headers=self.headers, files=[("files", item) for item in attachments])

    def test_chat_upload_matrix_and_document_extraction(self):
        documents = [
            ("notes.pdf", pdf_bytes(), "visit note"),
            ("notes.docx", docx_bytes(), "| 右眼 | 16 mmHg |"),
            ("notes.pptx", pptx_bytes(), "幻灯片 1\n复诊随访"),
            ("notes.xlsx", xlsx_bytes(), "| 3 | 复查 |  | 18 |"),
            ("notes.csv", "眼别,眼压\n右眼,16".encode("gbk"), "| 右眼 | 16 |"),
            ("notes.tsv", "眼别\t眼压\n左眼\t18".encode("utf-16"), "| 左眼 | 18 |"),
            ("notes.txt", "复查𠀀".encode("gb18030"), "复查𠀀"),
            ("notes.md", "# 检查记录".encode("utf-8-sig"), "# 检查记录"),
            ("notes.json", '{"眼别": "右眼"}'.encode(), '"眼别": "右眼"'),
            ("notes.html", b"<style>secret</style><script>secret</script><table><tr><td>OD</td><td>16</td></tr></table>",
             "OD | 16"),
            ("notes.htm", b"<p>visit note</p>", "visit note"),
            ("notes.xml", "<?xml version='1.0' encoding='UTF-16'?><visit>复诊</visit>".encode("utf-16"), "复诊"),
        ]
        pictures = [
            ("jpg", "JPEG"), ("jpeg", "JPEG"), ("png", "PNG"), ("webp", "WEBP"),
            ("bmp", "BMP"), ("tif", "TIFF"), ("tiff", "TIFF"), ("gif", "GIF"),
        ]
        fixtures = [(name, data) for name, data, _ in documents]
        fixtures += [(f"photo.{ext}", image_bytes(image_format)) for ext, image_format in pictures]
        by_name = {}
        for batch in (fixtures[:10], fixtures[10:]):
            response = self.batch(batch)
            self.assertEqual(response.status_code, 201, response.text)
            result = response.json()
            self.assertEqual(len(result["uploaded_attachment_ids"]), len(batch))
            by_name.update({item["file_name"]: item for item in result["attachments"]})
        self.assertEqual(len(by_name), len(fixtures))
        for name, data in fixtures:
            self.assertEqual(by_name[name]["size_bytes"], len(data))
            self.assertTrue(by_name[name]["media_type"])
            self.assertEqual(by_name[name]["page_count"], 1)
        for name, _, expected in documents:
            with self.subTest(name=name):
                result = service.read_for_chat(self.first["user"]["id"], self.user_session,
                                               by_name[name]["attachment_id"])
                self.assertIn(expected, result["content"])
                self.assertNotIn("secret", result["content"])
                if name.endswith(".xlsx"):
                    self.assertEqual(result["sheets"], ["右眼", "左眼"])
                    self.assertIn("| 1 | 眼压 | 16 |", result["content"])
        for ext, _ in pictures:
            self.assertEqual(by_name[f"photo.{ext}"]["file_kind"], "image")

    def test_chat_rejected_batch_names_bad_file_and_preserves_existing_rows(self):
        self.assertEqual(self.batch([("existing.txt", b"exists")]).status_code, 201)
        existing = repository.list_session_attachments(self.user_session)
        pdf = PdfWriter()
        pdf.add_blank_page(width=100, height=100)
        pdf.encrypt("example")
        encrypted = io.BytesIO()
        pdf.write(encrypted)
        rejected = [
            ("empty.txt", b"", 422), ("fake.png", b"notes", 422), ("fake.pdf", b"notes", 422),
            ("bad.pdf", b"%PDF-x", 422), ("locked.pdf", encrypted.getvalue(), 422),
            ("long.pdf", pdf_bytes(31), 413), ("bad.png", png_bytes()[:20], 422),
            ("bad.json", b"{", 422), ("bad.xml", b"<!DOCTYPE x [<!ENTITY test 'example'>]><x/>", 422),
            ("bad.docx", b"invalid", 422),
            ("huge.docx", office_bytes({"word/document.xml": "<document/>",
                                        "other.xml": " " * (10 * 1024 * 1024 + 1)}), 422),
        ]
        rejected += [(f"unknown.{ext}", b"data", 415) for ext in ("doc", "xls", "ppt", "dcm", "zip", "exe")]
        for name, data, code in rejected:
            with self.subTest(name=name):
                failed = self.batch([("good.txt", b"valid"), (name, data)])
                self.assertEqual(failed.status_code, code, failed.text)
                self.assertIn(name, failed.json()["detail"])
                self.assertEqual(repository.list_session_attachments(self.user_session), existing)

        real_store = service.store_attachment

        def store(identity, session_id, name, data, pages):
            if name == "second.txt":
                raise OSError("synthetic write failure")
            return real_store(identity, session_id, name, data, pages)

        with patch.object(service, "store_attachment", side_effect=store):
            with self.assertRaisesRegex(OSError, "synthetic write failure"):
                self.batch([("first.txt", b"one"), ("second.txt", b"two")])
        self.assertEqual(repository.list_session_attachments(self.user_session), existing)

    def test_preview_uses_first_frame_and_leaves_original_private_and_unchanged(self):
        original = image_bytes("TIFF", frames=2, size=(2000, 400))
        result = self.batch([("photos.tiff", original), ("page.html", b"<p>Original</p>")]).json()
        image_id, html_id = result["uploaded_attachment_ids"]
        url = f"{PREFIX}/attachments/{image_id}/content"
        self.assertEqual(self.client.get(url, headers=self.headers).content, original)
        preview = self.client.get(f"{url}?preview=1", headers=self.headers)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.headers["content-type"], "image/png")
        self.assertEqual(preview.headers["cache-control"], "no-store")
        self.assertEqual(preview.headers["x-content-type-options"], "nosniff")
        with Image.open(io.BytesIO(preview.content)) as rendered:
            self.assertEqual(rendered.size, (1600, 320))
            self.assertEqual(rendered.getpixel((0, 0)), (255, 0, 0, 255))
            self.assertNotIn("exif", rendered.info)
        self.assertEqual(self.client.get(f"{url}?preview=1", headers=self.other).status_code, 404)
        html_url = f"{PREFIX}/attachments/{html_id}/content"
        self.assertEqual(self.client.get(f"{html_url}?preview=1", headers=self.headers).status_code, 415)
        html = self.client.get(html_url, headers=self.headers)
        self.assertEqual(html.content, b"<p>Original</p>")
        self.assertEqual(html.headers["content-disposition"], "attachment")

    def test_filename_limit_preserves_extension(self):
        upload = self.batch([("a" * 140 + ".TXT", b"notes")])
        self.assertEqual(upload.status_code, 201, upload.text)
        name = upload.json()["attachments"][0]["file_name"]
        self.assertEqual(len(name), 120)
        self.assertTrue(name.endswith(".TXT"))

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
