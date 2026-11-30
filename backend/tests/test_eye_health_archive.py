"""眼健康档案的 HTTP 契约，共享存储及离线并发回归。"""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

import support

from fastapi.testclient import TestClient

import main
from core import config, db
import database
from modules.eye_records.archive.service import ARCHIVE_CONSENT_VERSION as CONSENT_VERSION

ROOT = "/api/eye-records/archive"
SELF = f"{ROOT}/members/self"
RECORDS = f"{SELF}/records"
GROWTH = "/api/eye-records/children"
CONSENT = {"nickname": "林阿姨", "consent": True, "consent_version": CONSENT_VERSION}
ANONYMOUS = {"X-Patient-Key": "figment"}


def pressure(date="2026-11-10", **updates):
    return {
        "project": "eye_pressure", "exam_date": date, "exam_time": "09:15", "method": "Goldmann",
        "source": {"type": "clinic", "name": "示例门诊", "entry_mode": "paste",
                   "text": f"{date} 09:15 Goldmann\r\n\r\n左眼眼压 16 mmHg\r\n右眼眼压 17 mmHg"},
        "review": "confirmed",
        "measurements": [{"eye": "left", "metric": "value", "raw_value": "16", "unit": "mmHg", "source_line": 3}],
    } | updates


def acuity():
    return {
        "project": "acuity", "exam_date": "2026-11-10", "correction": "uncorrected",
        "source": {"type": "school", "entry_mode": "manual", "text": "右眼 0.80，左眼 1.00"},
        "review": "confirmed",
        "measurements": [
            {"eye": "right", "metric": "value", "raw_value": " 0.80 ", "unit": "小数记录法", "source_line": 1},
            {"eye": "left", "metric": "value", "raw_value": "1.00", "unit": "小数记录法", "source_line": 1},
        ],
    }


class EyeHealthArchiveTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(support.temp_database())
        self.enterContext(support.offline_services())
        self.enterContext(patch.object(config, "EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED", True))
        self.enterContext(patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", True))
        self.client = TestClient(main.app)
        self.first = self.headers("archive-first")
        self.second = self.headers("archive-second")

    @staticmethod
    def headers(name):
        return {"Authorization": "Bearer " + support.make_user(name)["token"]}

    def expect(self, response, status):
        self.assertEqual(response.status_code, status, response.text)
        if response.request.url.path.startswith(ROOT):
            self.assertEqual(response.headers["cache-control"], "no-store")
        if status == 204:
            self.assertEqual(response.content, b"")
            return None
        return response.json()

    def enable(self, headers=None, **updates):
        response = self.client.put(SELF, headers=headers or self.first, json=CONSENT | updates)
        return self.expect(response, 200)["member"]

    def create(self, data, req="a", path=RECORDS):
        return self.expect(self.client.post(path, headers=self.first, json={"request_id": req * 32, "data": data}), 201)["record"]

    def child(self, character="a"):
        payload = {"request_id": character * 32, "nickname": "小禾", "guardian_consent": True}
        return self.expect(self.client.post(GROWTH, headers=self.first, json=payload), 201)["id"]

    def test_member_enrollment_and_identity(self):
        public = self.expect(self.client.get(f"{ROOT}/availability", headers=self.first), 200)
        self.assertEqual(public, {"collection_enabled": True, "child_collection_enabled": True, "consent_version": CONSENT_VERSION})
        first = self.expect(self.client.get(f"{ROOT}/members", headers=self.first), 200)["items"]
        self.assertEqual(first, [{"id": "self", "kind": "self", "nickname": "本人", "consent_at": None, "consent_version": None}])
        self.expect(self.client.get(RECORDS, headers=self.first), 404)
        self.expect(self.client.get(f"{ROOT}/members", headers=ANONYMOUS), 401)
        self.expect(self.client.get(f"{ROOT}/members", headers={"Authorization": "Bearer expired"}), 401)
        self.expect(self.client.get(RECORDS, headers=ANONYMOUS), 401)
        self.expect(self.client.put(SELF, headers=self.first, json=CONSENT | {"consent_version": "old"}), 409)
        self.expect(self.client.put(SELF, headers=self.first, json=CONSENT | {"consent": False}), 422)
        enabled = self.enable()
        self.assertEqual(enabled, self.enable())
        self.assertEqual(self.enable(nickname="林女士")["consent_at"], enabled["consent_at"])
        self.enable(self.second, nickname="张先生")
        private = self.create(pressure())
        unrelated = self.expect(self.client.get(RECORDS, headers=self.second), 200)
        self.assertEqual(unrelated, {"items": [], "next_cursor": None})
        self.expect(self.client.get(f"{RECORDS}/{private['id']}", headers=self.second), 404)

    def test_timeline_pagination_and_sort_use_corrected_exam_date(self):
        self.enable()
        earlier = self.create(pressure())
        later = self.create(pressure("2026-11-18"), "b")
        undated = self.create(pressure(None, exam_time=None, review="pending"), "c")
        first_page = self.expect(self.client.get(RECORDS, headers=self.first, params={"limit": 1}), 200)
        self.assertEqual(first_page["items"][0]["id"], later["id"])
        cursor = first_page["next_cursor"]
        remaining = self.expect(self.client.get(RECORDS, headers=self.first, params={"cursor": cursor}), 200)
        self.assertEqual([item["id"] for item in remaining["items"]], [earlier["id"]])
        self.expect(self.client.get(RECORDS, headers=self.first, params={"cursor": cursor + "x"}), 422)
        self.expect(self.client.get(RECORDS, headers=self.first, params={"cursor": cursor, "date_status": "pending"}), 422)
        self.enable(self.second)
        self.expect(self.client.get(RECORDS, headers=self.second, params={"cursor": cursor}), 422)
        pending = self.expect(self.client.get(RECORDS, headers=self.first, params={"date_status": "pending"}), 200)
        self.assertEqual([item["id"] for item in pending["items"]], [undated["id"]])
        form = {"request_id": "d" * 32, "expected_revision": 1, "data": pressure("2026-11-22")}
        updated = self.expect(self.client.patch(f"{RECORDS}/{earlier['id']}", headers=self.first, json=form), 200)["record"]
        self.assertEqual(updated["created_at"], earlier["created_at"])
        self.assertEqual(updated["revision"], 2)
        dated = self.expect(self.client.get(RECORDS, headers=self.first), 200)
        self.assertEqual([item["id"] for item in dated["items"]], [earlier["id"], later["id"]])
        self.assertNotIn("source_text", dated["items"][0])

    def test_pressure_comparison_uses_each_eye_and_original_line(self):
        self.enable()
        first = self.create(pressure())
        extra = [{"eye": "right", "metric": "value", "raw_value": "17", "unit": "mmHg", "source_line": 4}]
        second = self.create(pressure("2026-11-24", measurements=extra + pressure()["measurements"]), "b")
        path = f"{SELF}/compare"
        selection = {"record_ids": [first["id"], second["id"]]}
        compared = self.expect(self.client.post(path, headers=self.first, json=selection), 200)
        self.assertEqual(compared["reasons"], [])
        self.assertEqual(compared["records"], [first, second])
        self.assertEqual(compared["pairs"], [
            {"eye": "right", "metric": "value", "comparable": False, "reasons": ["measurement_missing"]},
            {"eye": "left", "metric": "value", "comparable": True, "reasons": []},
        ])
        update = {"request_id": "c" * 32, "expected_revision": 1,
                  "data": pressure("2026-11-24", method="回弹式", exam_time="09:16")}
        self.expect(self.client.patch(f"{RECORDS}/{second['id']}", headers=self.first, json=update), 200)
        mismatch = self.expect(self.client.post(path, headers=self.first, json=selection), 200)
        self.assertEqual(mismatch["pairs"], [])
        self.assertEqual(mismatch["reasons"], ["method_mismatch", "time_mismatch"])
        self.assertEqual(mismatch["records"][0]["data"]["source"]["text"], pressure()["source"]["text"])

    def test_validation_fails_closed_and_keeps_conflict_excerpts_printable(self):
        self.enable()
        number = pressure()["measurements"][0]
        for invalid in (
            pressure(measurements=[number | {"source_line": 2}]),
            pressure(measurements=[number | {"source_line": None}]),
            pressure(measurements=[number, number]),
            pressure(review="laterality_conflict"),
            pressure(None),
            pressure("2026-1-1"),
        ):
            response = self.client.post(RECORDS, headers=self.first, json={"request_id": "a" * 32, "data": invalid})
            self.expect(response, 422)
            self.assertNotIn("左眼眼压 16", response.text)
        failure = self.client.post(RECORDS, headers=self.first, json={
            "request_id": "a" * 32, "data": pressure(), "额外的检查单私密内容": True,
        })
        self.expect(failure, 422)
        self.assertNotIn("额外的检查单私密内容", failure.text)
        conflict = self.create(pressure(None, exam_time=None, review="laterality_conflict", measurements=[]))
        result = self.expect(self.client.post(f"{SELF}/print", headers=self.first, json={"record_ids": [conflict["id"]]}), 200)
        self.assertEqual(result["records"], [conflict])

    def test_parallel_writes_retry_history_and_delete_as_one_lifecycle(self):
        self.enable()
        form = {"request_id": "a" * 32, "data": pressure()}
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _: self.client.post(RECORDS, headers=self.first, json=form), range(2)))
        created, replay = [self.expect(response, 201)["record"] for response in responses]
        self.assertEqual(created, replay)
        record_id = created["id"]
        record_path = f"{RECORDS}/{record_id}"
        edits = [{"request_id": char * 32, "expected_revision": 1, "data": pressure(day)}
                 for char, day in [("b", "2026-11-11"), ("c", "2026-11-12")]]
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda edit: self.client.patch(record_path, headers=self.first, json=edit), edits))
        self.assertCountEqual([r.status_code for r in responses], [200, 409])
        accepted = edits[next(index for index, response in enumerate(responses) if response.status_code == 200)]
        current = self.expect(self.client.patch(record_path, headers=self.first, json=accepted), 200)["record"]
        self.assertEqual(current["revision"], 2)
        detail = self.expect(self.client.get(record_path, headers=self.first), 200)
        self.assertEqual(detail["history"], [{"revision": 1, "updated_at": created["updated_at"], "data": created["data"]}])
        self.assertEqual(self.expect(self.client.post(RECORDS, headers=self.first, json=form), 201)["record"], current)
        self.expect(self.client.post(RECORDS, headers=self.first, json=form | {"data": pressure("2026-10-15")}), 409)
        noop = {"request_id": "d" * 32, "expected_revision": 2, "data": current["data"]}
        self.assertEqual(self.expect(self.client.patch(record_path, headers=self.first, json=noop), 200)["record"], current)
        self.expect(self.client.delete(record_path, headers=self.first), 204)
        self.expect(self.client.get(record_path, headers=self.first), 404)
        self.expect(self.client.post(RECORDS, headers=self.first, json=form), 404)
        self.expect(self.client.post(f"{SELF}/print", headers=self.first, json={"record_ids": [record_id]}), 404)
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM eye_archive_revisions").fetchone()[0], 0)
            requests = conn.execute("SELECT record_id, fingerprint, deleted FROM eye_archive_requests").fetchall()
            self.assertTrue(all(tuple(row) == (None, None, 1) for row in requests))

    def test_scope_and_collection_matrix(self):
        self.enable()
        child = self.child()
        path = f"{ROOT}/members/{child}"
        first = self.create(pressure(), path=f"{path}/records")
        second = self.create(pressure("2026-11-25"), "b", path=f"{path}/records")
        personal = self.create(pressure())
        child_record = f"{path}/records/{first['id']}"
        for credentials in (self.second, ANONYMOUS):
            expected = 404 if credentials == self.second else 401
            self.expect(self.client.get(child_record, headers=credentials), expected)
            self.expect(self.client.patch(child_record, headers=credentials, json={}), expected)
            self.expect(self.client.delete(child_record, headers=credentials), expected)
        for endpoint in ("print", "compare"):
            response = self.client.post(f"{path}/{endpoint}", headers=self.first, json={"record_ids": [first["id"], personal["id"]]})
            self.assertEqual(self.expect(response, 404), {"detail": "档案或记录不存在"})
        with patch.object(config, "EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED", False):
            self.expect(self.client.post(RECORDS, headers=self.first, json={"request_id": "b" * 32, "data": pressure()}), 503)
            self.expect(self.client.get(child_record, headers=self.first), 200)
            self.expect(self.client.post(f"{path}/compare", headers=self.first, json={"record_ids": [first["id"], second["id"]]}), 200)
            self.expect(self.client.delete(child_record, headers=self.first), 204)
        with patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", False):
            self.expect(self.client.post(f"{path}/records", headers=self.first, json={"request_id": "c" * 32, "data": pressure()}), 503)
            self.create(pressure(), "c")

    def test_legacy_and_archive_share_record_id_revision_and_deletion(self):
        child = self.child()
        path = f"{ROOT}/members/{child}/records"
        legacy_path = f"{GROWTH}/{child}/exams"
        original = self.create(acuity(), path=path)
        record_id = original["id"]
        supplemental = self.create(pressure("2026-11-22"), "e", path=path)
        merged_page = self.expect(self.client.get(path, headers=self.first), 200)
        self.assertEqual([row["id"] for row in merged_page["items"]], [supplemental["id"], record_id])
        self.assertEqual(original["data"]["measurements"][0]["raw_value"], " 0.80 ")
        growth = self.expect(self.client.get(f"{GROWTH}/{child}", headers=self.first), 200)["records"]
        self.assertEqual([record["id"] for record in growth], [record_id])
        self.assertEqual(growth[0]["eyes"]["right"]["value"], "0.80")
        self.expect(self.client.patch(f"{legacy_path}/{record_id}", headers=self.first,
                                      json={"expected_revision": 1, "source_text": "新抄录\n右眼 0.80，左眼 1.00"}), 200)
        detail = self.expect(self.client.get(f"{path}/{record_id}", headers=self.first), 200)
        self.assertEqual(detail["record"]["data"]["review"], "pending")
        self.assertTrue(all(value["source_line"] is None for value in detail["record"]["data"]["measurements"]))
        self.assertEqual(detail["history"][0]["data"], original["data"])
        correct = {"expected_revision": 2, "request_id": "b" * 32, "data": acuity() | {"exam_date": "2026-11-18"}}
        self.expect(self.client.patch(f"{path}/{record_id}", headers=self.first, json=correct), 200)
        old_api = self.expect(self.client.get(f"{GROWTH}/{child}", headers=self.first), 200)["records"]
        self.assertEqual(old_api[0]["exam_date"], "2026-11-18")
        self.expect(self.client.delete(f"{legacy_path}/{record_id}", headers=self.first), 204)
        self.expect(self.client.get(f"{path}/{record_id}", headers=self.first), 404)
        self.expect(self.client.post(path, json={"request_id": "a" * 32, "data": acuity()}, headers=self.first), 404)

    def test_migration_replays_existing_growth_records_without_inventing_history(self):
        child = self.child()
        form = {"request_id": "b" * 32, "project": "acuity", "source": "school", "source_text": "左眼 0.9",
                "exam_date": "2026-11-10", "unit": "小数记录法", "review": "confirmed", "eyes": {"left": {"value": "0.9"}}}
        legacy = f"{GROWTH}/{child}/exams"
        exam = self.expect(self.client.post(legacy, json=form, headers=self.first), 201)
        with closing(sqlite3.connect(self.db)) as conn:
            for name in ("requests", "revisions", "exam_details", "records", "self_members", "cursor_key"):
                conn.execute(f"DROP TABLE eye_archive_{name}")
        database.init_db()
        database.init_db()
        path = f"{ROOT}/members/{child}/records/{exam['id']}"
        detail = self.expect(self.client.get(path, headers=self.first), 200)
        self.assertEqual(detail["history"], [])
        self.assertEqual(detail["record"]["data"]["source"]["entry_mode"], "legacy")
        self.assertIsNone(detail["record"]["data"]["measurements"][0]["source_line"])
        self.expect(self.client.delete(path, headers=self.first), 204)
        self.expect(self.client.post(legacy, json=form, headers=self.first), 404)
