"""就医导航：匿名可用、事实可辨、过期撤值、纠错不改写公开值。"""

from __future__ import annotations

from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from core import db
from main import app
from modules.care_nav import repository, service
from support import make_user, temp_database

PREFIX = "/api/care-nav"
FORBIDDEN_KEYS = {
    "level", "decision", "card", "window", "score", "distance", "rank", "weight",
    "recommend", "nearby", "paid", "tier", "vip", "tier_hint", "deadline",
}


def keys_of(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from keys_of(child)
    elif isinstance(value, list):
        for child in value:
            yield from keys_of(child)


class CareNavTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(temp_database())
        with db.connect() as conn:
            repository.init_schema(conn)
        service._submissions.clear()
        self.client = TestClient(app, headers={"Authorization": "Bearer " + make_user("care-nav-user")["token"]})
        self.addCleanup(self.client.close)

    def test_authenticated_cities_and_search(self):
        self.assertEqual(self.client.get(f"{PREFIX}/cities", headers={"Authorization": "Bearer invalid"}).status_code, 401)
        cities = self.client.get(f"{PREFIX}/cities")
        self.assertEqual(cities.status_code, 200)
        self.assertIn("杭州", [item["city"] for item in cities.json()["cities"]])
        self.assertEqual(
            set(cities.json()), {"cities", "source_label", "updated_at", "rule_version"}
        )
        result = self.client.get(f"{PREFIX}/campuses", params={"city": "杭州"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["total"], 2)
        self.assertEqual(len(result.json()["items"]), 2)
        filtered = self.client.get(f"{PREFIX}/campuses", params={"city": "杭州", "q": "城西"})
        self.assertEqual([i["campus_id"] for i in filtered.json()["items"]], ["nav-hz-002"])
        self.assertEqual(self.client.get(f"{PREFIX}/campuses", params={"city": "不存在"}).status_code, 422)
        self.assertEqual(
            self.client.get(f"{PREFIX}/campuses", params={"city": "杭州", "limit": 51}).status_code, 422
        )

    def test_detail_masks_expired_and_has_no_triage_fields(self):
        response = self.client.get(f"{PREFIX}/campuses/nav-hz-001")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        fields = {item["key"]: item for item in body["fields"]}
        self.assertEqual(fields["address"]["verification_state"], "verified")
        self.assertIsNotNone(fields["address"]["value"])
        floor = fields["clinic_floor"]
        self.assertEqual(floor["verification_state"], "expired")
        self.assertIsNone(floor["value"])
        self.assertIsNotNone(floor["source_label"])
        self.assertIsNotNone(floor["verified_at"])
        self.assertIsNotNone(floor["valid_until"])
        self.assertIsNotNone(floor["pending_text"])
        link = body["official_links"][0]
        self.assertTrue(link["target_org"])
        self.assertTrue(link["url"])
        self.assertIn("官网", link["target_org"])
        self.assertIn("以医院官方渠道为准", body["disclaimer"])
        self.assertFalse(FORBIDDEN_KEYS.intersection(keys_of(body)))
        pending = self.client.get(f"{PREFIX}/campuses/nav-nb-001").json()
        self.assertEqual(pending["fields"][0]["verification_state"], "pending_review")
        self.assertIsNone(pending["fields"][0]["value"])
        self.assertEqual(self.client.get(f"{PREFIX}/campuses/nope").json(), {"detail": "院区不存在"})
        self.assertEqual(self.client.get(f"{PREFIX}/campuses/nope").status_code, 404)

    def test_correction_is_pending_only_and_does_not_change_public_value(self):
        before = self.client.get(f"{PREFIX}/campuses/nav-hz-001").json()
        response = self.client.post(f"{PREFIX}/corrections", json={
            "campus_id": "nav-hz-001", "field_key": "clinic_floor",
            "suggested_text": "眼科门诊在门诊楼 4 层",
            "source_url": "https://www.example.cn/notice",
        })
        self.assertEqual(response.status_code, 202)
        body = response.json()
        self.assertEqual(body["state"], "submitted")
        self.assertEqual(body["campus_id"], "nav-hz-001")
        after = self.client.get(f"{PREFIX}/campuses/nav-hz-001").json()
        self.assertEqual(after["fields"], before["fields"])
        pending = repository.pending_corrections()
        self.assertEqual(pending[0]["suggested_text"], "眼科门诊在门诊楼 4 层")
        self.assertEqual(pending[0]["state"], "submitted")
        self.assertEqual(
            self.client.post(f"{PREFIX}/corrections", json={
                "campus_id": "nav-hz-001", "field_key": "no-such-field", "suggested_text": "更正",
            }).status_code, 422
        )
        self.assertEqual(
            self.client.post(f"{PREFIX}/corrections", json={
                "campus_id": "nope", "field_key": "address", "suggested_text": "更正",
            }).status_code, 404
        )

    def test_correction_rate_limit(self):
        payload = {"campus_id": "nav-hz-001", "field_key": "address", "suggested_text": "有新地址"}
        with patch.object(service, "_RATE_MAX", 1):
            self.assertEqual(self.client.post(f"{PREFIX}/corrections", json=payload).status_code, 202)
            limited = self.client.post(f"{PREFIX}/corrections", json=payload)
            self.assertEqual(limited.status_code, 429)
            self.assertEqual(limited.json(), {"detail": "提交过于频繁，请稍后再试"})
