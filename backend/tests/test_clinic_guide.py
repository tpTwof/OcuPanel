"""门诊宣教：门店隔离、草稿/发布分离、撤回恢复、匿名扫码与四元组统计。"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import date, timedelta
from unittest import TestCase

from fastapi.testclient import TestClient

from core import db
from main import app
from modules.clinic_guide import repository, service
from support import make_user, temp_database

PREFIX = "/api/clinic-guide"
PRIVATE_FIELDS = {"name", "patient_name", "phone_number", "contact_name", "question_text",
                  "answer_text", "note", "remark", "paid", "tier", "vip", "exam_value"}


class ClinicGuideTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(temp_database())
        with db.connect() as conn:
            repository.init_schema(conn)
        self.first = make_user("guide-first")
        self.second = make_user("guide-second")
        self.headers = {"Authorization": f"Bearer {self.first['token']}"}
        self.other = {"Authorization": f"Bearer {self.second['token']}"}
        service.bind_store("store-a", self.first["user"]["id"])
        service.bind_store("store-b", self.second["user"]["id"])
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.today = date.today()
        self.valid_until = (self.today + timedelta(days=30)).isoformat()

    def code_of(self, guide_id: str) -> str:
        row = repository.get_guide(self.first["user"]["id"], guide_id)
        return row["guide_code"]

    def create(self, store_id: str = "store-a", headers: dict | None = None):
        return self.client.post(f"{PREFIX}/stores/{store_id}/guides", headers=headers or self.headers, json={
            "store_name": "明澈眼科门诊部（城东店）",
            "campus_scope": ["杭州市第一人民医院城北院区"],
            "contact_label": "门诊前台", "contact_phone": "0571-8899 0001",
        })

    def patch(self, guide_id: str, revision: int, answer: str):
        return self.client.patch(f"{PREFIX}/guides/{guide_id}", headers=self.headers, json={
            "expected_revision": revision,
            "items": [{"key": "route", "question": "眼科门诊怎么走？", "answer": answer,
                       "source_label": "门店前台确认"}],
        })

    def publish(self, guide_id: str, revision: int):
        return self.client.post(f"{PREFIX}/guides/{guide_id}/publish", headers=self.headers, json={
            "expected_revision": revision,
            "campus_scope": ["杭州市第一人民医院城北院区"],
            "confirmed_date": self.today.isoformat(), "valid_until": self.valid_until,
            "contact_phone": "0571-8899 0001",
        })

    def test_store_isolation_and_auth(self):
        created = self.create()
        self.assertEqual(created.status_code, 201)
        guide_id = created.json()["guide_id"]
        self.assertEqual(created.json()["status"], "draft")
        self.assertEqual(created.json()["version"], 0)
        self.assertEqual(created.json()["revision"], 1)
        self.assertEqual(created.json()["items"], [])
        self.assertEqual(self.create("store-a", self.other).status_code, 404)
        self.assertEqual(self.create("store-a", self.other).json(), {"detail": "指南不存在"})
        self.assertEqual(self.client.patch(f"{PREFIX}/guides/{guide_id}", headers=self.other,
                                           json={"expected_revision": 1}).status_code, 404)
        self.assertEqual(self.client.post(f"{PREFIX}/guides/{guide_id}/publish", headers=self.other,
                                          json={"expected_revision": 1}).status_code, 404)
        self.assertEqual(self.client.get(f"{PREFIX}/guides/{guide_id}/versions", headers=self.other).status_code, 404)
        self.assertEqual(self.client.get(f"{PREFIX}/stores/store-a/stats", headers=self.other).status_code, 404)
        self.assertEqual(self.client.get(f"{PREFIX}/stores/store-a/stats").status_code, 401)
        self.assertEqual(self.client.get(f"{PREFIX}/stores/store-a/stats").json(), {"detail": "未登录"})
        self.assertEqual(
            self.client.get(f"{PREFIX}/stores/store-a/stats",
                            headers={"Authorization": "Bearer expired"}).json(),
            {"detail": "登录已过期，请重新登录"},
        )

    def test_draft_does_not_change_published_version(self):
        guide_id = self.create().json()["guide_id"]
        self.assertEqual(self.patch(guide_id, 1, "草稿答案").status_code, 200)
        published = self.publish(guide_id, 2)
        self.assertEqual(published.status_code, 200)
        self.assertEqual(published.json()["version"], 1)
        self.assertEqual(published.json()["items"][0]["answer"], "草稿答案")
        changed = self.patch(guide_id, 3, "未发布的新答案")
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json()["items"][0]["answer"], "草稿答案")
        public = self.client.get(f"{PREFIX}/public/{self.code_of(guide_id)}", headers=self.headers)
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.json()["items"][0]["answer"], "草稿答案")
        self.assertEqual(public.json()["print_items"][0]["text"], "草稿答案")
        self.assertEqual(
            self.patch(guide_id, 1, "旧修订号").status_code, 409
        )

    def test_withdraw_restores_latest_valid_or_pauses(self):
        guide_id = self.create().json()["guide_id"]
        self.patch(guide_id, 1, "第一版答案")
        self.assertEqual(self.publish(guide_id, 2).json()["version"], 1)
        self.patch(guide_id, 3, "第二版答案")
        self.assertEqual(self.publish(guide_id, 4).json()["version"], 2)
        withdrawn = self.client.post(f"{PREFIX}/guides/{guide_id}/withdraw", headers=self.headers,
                                     json={"reason": "楼层写错"})
        self.assertEqual(withdrawn.status_code, 200)
        self.assertEqual(withdrawn.json()["withdrawn_version"], 2)
        self.assertEqual(withdrawn.json()["active_version"], 1)
        self.assertEqual(withdrawn.json()["restored_version"], 1)
        public = self.client.get(f"{PREFIX}/public/{self.code_of(guide_id)}", headers=self.headers).json()
        self.assertEqual(public["version"], 1)
        self.assertEqual(public["items"][0]["answer"], "第一版答案")
        versions = self.client.get(f"{PREFIX}/guides/{guide_id}/versions", headers=self.headers).json()
        self.assertEqual([v["version"] for v in versions["items"]], [2, 1])
        self.assertEqual(versions["items"][0]["state"], "withdrawn")
        self.assertEqual(versions["items"][1]["state"], "active")
        second = self.client.post(f"{PREFIX}/guides/{guide_id}/withdraw", headers=self.headers,
                                  json={"reason": "再次撤回"})
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["withdrawn_version"], 1)
        self.assertIsNone(second.json()["active_version"])
        self.assertEqual(second.json()["status"], "paused")

        paused_id = self.create().json()["guide_id"]
        self.patch(paused_id, 1, "唯一版本")
        self.publish(paused_id, 2)
        paused = self.client.post(f"{PREFIX}/guides/{paused_id}/withdraw", headers=self.headers,
                                  json={"reason": "合作暂停", "restore_latest_valid": False})
        self.assertEqual(paused.json()["status"], "paused")
        self.assertIsNone(paused.json()["active_version"])
        public = self.client.get(f"{PREFIX}/public/{self.code_of(paused_id)}", headers=self.headers).json()
        self.assertEqual(public["status"], "paused")
        self.assertEqual(public["items"], [])
        self.assertEqual(public["contact"]["phone"], "0571-8899 0001")
        self.assertEqual(
            self.client.post(f"{PREFIX}/guides/{paused_id}/withdraw", headers=self.headers,
                             json={"reason": "没有可撤回版本"}).status_code, 409
        )

    def test_published_guide_requires_login(self):
        guide_id = self.create().json()["guide_id"]
        self.patch(guide_id, 1, "公开答案")
        self.publish(guide_id, 2)
        code = self.code_of(guide_id)
        response = self.client.get(f"{PREFIX}/public/{code}", headers={"Authorization": "Bearer invalid"})
        self.assertEqual(response.status_code, 401)
        response = self.client.get(f"{PREFIX}/public/{code}", headers=self.other)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "published")
        self.assertEqual(self.client.get(f"{PREFIX}/public/nope", headers=self.headers).json(), {"detail": "指南未找到"})

    def test_stats_have_only_four_tuple_and_no_private_fields(self):
        guide_id = self.create().json()["guide_id"]
        self.patch(guide_id, 1, "统计用答案")
        self.publish(guide_id, 2)
        self.client.get(f"{PREFIX}/public/{self.code_of(guide_id)}", headers=self.headers)
        service.record_event("store-a", 1, "print")
        stats = self.client.get(f"{PREFIX}/stores/store-a/stats", headers=self.headers).json()
        results = {(item["version"], item["result"]) for item in stats["items"]}
        self.assertIn((1, "view"), results)
        self.assertIn((1, "print"), results)
        for item in stats["items"]:
            self.assertEqual(set(item), {"version", "result", "count", "last_at"})
        self.assertTrue(PRIVATE_FIELDS.isdisjoint(keys_of(stats)))
        with db.connect() as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(clinic_guide_events)")}
        self.assertEqual(columns, {"id", "store_id", "version", "result", "created_at"})
        self.assertEqual(service.record_event.__code__.co_varnames[:3], ("store_id", "version", "result"))


def keys_of(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from keys_of(child)
    elif isinstance(value, list):
        for child in value:
            yield from keys_of(child)
