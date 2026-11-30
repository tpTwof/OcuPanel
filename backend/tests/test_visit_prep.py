from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from support import make_user, offline_services, temp_database
from core import config, db
from main import app
from modules.visit_prep import service

SHEETS = "/api/visit-prep/sheets"


def fixture_content(title="  陪家人复诊  "):
    return {
        "title": title,
        "subject_label": None,
        "location": "例示医院\n东院区",
        "appointment": {"date": "2028-02-29", "time": None},
        "items": [
            {"id": "1" * 32, "text": "预约凭证", "included": True},
            {"id": "2" * 32, "text": "备用眼镜", "included": False},
        ],
        "questions": ["下次复诊要带哪份资料？"],
    }


class VisitPrepTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(temp_database())
        stack.enter_context(offline_services())
        stack.enter_context(patch.object(config, "VISIT_PREP_COLLECTION_ENABLED", True))
        self.first = make_user("visit-first")
        self.second = make_user("visit-second")
        self.headers = {"Authorization": f"Bearer {self.first['token']}"}
        self.other = {"Authorization": f"Bearer {self.second['token']}"}
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def create(self, key="a" * 32, content=None, authorization=None, headers=None):
        response = self.client.post(SHEETS, headers={**(headers or self.headers), "Idempotency-Key": key}, json={
            "authorization": authorization or {
                "role": "authorized_adult", "notice_version": "visit-prep-storage-v1", "confirmed": True,
            },
            "content": fixture_content() if content is None else content,
        })
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response

    def test_list_projects_fields_and_scopes_cursor_to_account(self):
        with patch.object(db, "now", return_value=db.now()):
            first = self.create()
            second = self.create("b" * 32, fixture_content("第二份"))
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        detail = first.json()
        self.assertEqual(first.headers["Location"], f"{SHEETS}/{detail['id']}")
        self.assertEqual(detail["content"]["title"], "陪家人复诊")
        self.assertEqual(detail["content"]["location"], "例示医院\n东院区")
        self.assertFalse(detail["content"]["items"][1]["included"])
        self.assertTrue(detail["created_at"].endswith("Z"))
        one, two = sorted([detail["id"], second.json()["id"]], reverse=True)
        first_page = self.client.get(SHEETS, params={"limit": 1}, headers=self.headers).json()
        self.assertEqual(set(first_page["items"][0]), {
            "id", "revision", "title", "subject_label", "location", "appointment", "updated_at",
        })
        self.assertEqual(first_page["items"][0]["id"], one)
        cursor = first_page["next_cursor"]
        next_page = self.client.get(SHEETS, params={"cursor": cursor}, headers=self.headers).json()
        self.assertEqual([item["id"] for item in next_page["items"]], [two])
        self.assertIsNone(next_page["next_cursor"])
        self.assertEqual(self.client.get(SHEETS, headers=self.other).json(), {"items": [], "next_cursor": None})
        self.assertEqual(self.client.get(SHEETS, params={"cursor": cursor}, headers=self.other).status_code, 422)
        self.assertEqual(self.client.get(SHEETS, params={"cursor": "bad"}, headers=self.headers).status_code, 422)

    def test_create_retry_returns_current_version_and_clears_deleted_payload(self):
        key = "a" * 32
        url = self.create(key).headers["Location"]
        same = self.create(key, fixture_content("陪家人复诊"))
        self.assertEqual(same.status_code, 200)
        self.assertNotIn("Location", same.headers)
        changed = self.create(key, fixture_content("另一份"))
        self.assertEqual(changed.status_code, 409)
        updated = self.client.put(url, headers=self.headers, json={
            "expected_revision": 1, "content": fixture_content("新版本"),
        })
        self.assertEqual(updated.status_code, 200)
        with patch.object(config, "VISIT_PREP_COLLECTION_ENABLED", False):
            self.assertEqual(self.create(key).json(), updated.json())
            self.assertEqual(self.create("b" * 32).status_code, 503)
            self.assertEqual(self.client.get(url, headers=self.headers).status_code, 200)
            self.assertEqual(self.client.put(url, headers=self.headers, json={
                "expected_revision": 2, "content": fixture_content(),
            }).status_code, 503)
            removed = self.client.delete(url, params={"expected_revision": 2}, headers=self.headers)
            self.assertEqual(removed.status_code, 204)
            self.assertEqual(removed.content, b"")
            self.assertEqual(removed.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get(url, headers=self.headers).status_code, 404)
        self.assertEqual(self.create(key).status_code, 410)
        with db.connect() as conn:
            tombstone = conn.execute("SELECT sheet_id, request_digest FROM visit_prep_creations").fetchone()
            self.assertEqual(tuple(tombstone), (None, None))
            self.assertEqual(conn.execute("SELECT count(*) FROM visit_prep_sheets").fetchone()[0], 0)
        with patch.object(db, "now", return_value=db.now() + service.IDEMPOTENCY_SECONDS + 1):
            self.assertEqual(self.create(key).status_code, 201)

    def test_isolation_precedes_body_and_query_validation(self):
        url = self.create().headers["Location"]
        for headers in (self.other, {"X-Patient-Key": "f" * 32}, {"Authorization": "Bearer expired"}):
            for method, extra in (
                ("GET", {}),
                ("PUT", {"content": '{"broken"', "headers": {"Content-Type": "application/json"}}),
                ("DELETE", {"params": {"expected_revision": "invalid"}}),
            ):
                response = self.client.request(method, url, **{
                    **extra, "headers": {**headers, **extra.get("headers", {})},
                })
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(response.json(), {"detail": "准备单不存在"})
        for method in ("GET", "POST"):
            response = self.client.request(method, SHEETS, headers={"X-Patient-Key": "f" * 32})
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        bad = self.client.request("PUT", url, content='{"broken"', headers={
            **self.headers, "Content-Type": "application/json",
        })
        self.assertEqual(bad.status_code, 422)
        self.assertNotIn("broken", bad.text)

    def test_concurrent_create_and_edit_share_single_database_version(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            created = list(pool.map(lambda _: self.create(), range(2)))
            self.assertEqual(sorted(result.status_code for result in created), [200, 201])
            self.assertEqual(len({result.json()["id"] for result in created}), 1)
            url = f"{SHEETS}/{created[0].json()['id']}"
            changes = list(pool.map(lambda title: self.client.put(url, headers=self.headers, json={
                "expected_revision": 1, "content": fixture_content(title),
            }), ("改动一", "改动二")))
        self.assertEqual(sorted(result.status_code for result in changes), [200, 409])
        current = self.client.get(url, headers=self.headers).json()
        self.assertEqual(current["revision"], 2)
        self.assertEqual(self.client.delete(url, params={"expected_revision": 1}, headers=self.headers).status_code, 409)

    def test_content_and_consent_validation(self):
        invalid_inputs = [
            {**fixture_content(), "appointment": {"date": "2027-02-29", "time": "10:00"}},
            {**fixture_content(), "appointment": {"date": "2028-02-29", "time": "24:00"}},
            {**fixture_content(), "items": [fixture_content()["items"][0]] * 2},
            {**fixture_content(), "questions": ["一"] * 4},
            {**fixture_content(), "title": "不" * 61},
        ]
        for content in invalid_inputs:
            response = self.create(content=content)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("input", response.json()["detail"][0])
        for authorization in (
            {"role": "self", "notice_version": "old", "confirmed": True},
            {"role": "self", "notice_version": "visit-prep-storage-v1", "confirmed": "true"},
        ):
            self.assertEqual(self.create(authorization=authorization).status_code, 422)
        guardian = {"role": "guardian", "notice_version": "visit-prep-guardian-v1", "confirmed": True}
        self.assertEqual(self.create(authorization=guardian).status_code, 503)

    def test_unexpected_error_cannot_be_cached_or_expose_contents(self):
        private_text = "不应回显的准备单内容"
        with patch.object(service, "list_sheets", side_effect=RuntimeError(private_text)):
            with self.assertLogs("uvicorn", level="ERROR") as logs:
                response = self.client.get(SHEETS, headers=self.headers)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn(private_text, response.text)
        self.assertNotIn(private_text, "\n".join(logs.output))
