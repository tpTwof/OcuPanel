"""Reminder, summary, and stored session regressions for authenticated accounts."""

from pathlib import Path
import sqlite3
import tempfile
import json
import unittest
from unittest.mock import patch

from test_chat_routes import ApiTestCase

from core import db
from modules.chat import repository as repo
from modules.chat.utils import repository as records


class PersonalRecordsTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.login_headers("personal-owner")
        self.other = self.login_headers("personal-other")
        session = self.client.post("/api/patient/sessions", headers=self.owner, json={}).json()["session"]
        self.sid = session["session_id"]
        self.path = f"/api/patient/sessions/{self.sid}"

    def test_reminder_requirements_and_account_isolation(self):
        reminder = self.path + "/reminders"
        for payload, status in (
            ({"due_text": "一周后"}, 400),
            ({"due_text": "明天", "source_kind": "patient_plan", "note": "停药"}, 409),
        ):
            self.assertEqual(self.client.post(reminder, headers=self.owner, json=payload).status_code, status)
        payload = {"due_text": "周三", "source_kind": "patient_plan", "note": "复查"}
        self.assertEqual(self.client.post(reminder, headers=self.other, json=payload).status_code, 404)
        saved = self.client.post(reminder, headers=self.owner, json=payload)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertIn("已记录", saved.json()["note"])
        self.assertEqual(self.client.get("/api/patient/personal", headers=self.other).json(),
                         {"reminders": [], "summaries": []})
        self.assertEqual(len(self.client.get("/api/patient/personal", headers=self.owner).json()["reminders"]), 1)

    def test_summary_identity_and_cascade(self):
        result = self.client.post(f"{self.path}/summary", headers=self.owner)
        self.assertEqual(result.status_code, 200, result.text)
        events = [json.loads(line) for line in result.text.splitlines()]
        self.assertEqual([event["type"] for event in events], ["start", "summary", "done"])
        self.assertTrue(events[1]["data"]["ai_generated"])
        self.assertTrue(events[1]["data"]["limits"])
        self.assertEqual(self.client.post(f"{self.path}/summary", headers=self.other).status_code, 404)
        self.assertEqual(self.client.delete(self.path, headers=self.owner).status_code, 200)
        self.assertEqual(records.list_summaries(self.sid), [])

    def test_stored_reminder_survives_additive_migration(self):
        self.client.post(f"{self.path}/reminders", headers=self.owner,
                         json={"due_text": "周三", "source_kind": "patient_plan"})
        with db.connect() as conn:
            for name in ("material_id", "material_line", "card_id"):
                conn.execute(f"ALTER TABLE care_reminders DROP COLUMN {name}")
            repo.init_schema(conn)
            repo.init_schema(conn)
        [reminder] = records.list_reminders(self.sid)
        self.assertEqual(reminder["due_text"], "周三")
        self.assertIsNone(reminder["material_id"])

class StateColumnMigrationTests(unittest.TestCase):
    def test_init_schema_adds_state_columns_to_a_legacy_database(self) -> None:
        """旧库只有老列时也要能补齐两列并建索引，且已有行不丢。"""
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "legacy.db"
            raw = sqlite3.connect(db_path)
            raw.execute(
                "CREATE TABLE care_sessions (id TEXT PRIMARY KEY, user_id TEXT,"
                " guest_key_hash TEXT, title TEXT, complaint TEXT, answers TEXT,"
                " flags TEXT, status TEXT, created_at REAL, updated_at REAL NOT NULL,"
                " last_card_id TEXT)"
            )
            raw.execute(
                "INSERT INTO care_sessions (id, title, updated_at) VALUES ('old1', '旧记录', 1.0)"
            )
            raw.commit()
            raw.close()
            with patch.object(db, "DB_PATH", db_path):
                with db.connect() as conn:
                    repo.init_schema(conn)
                    columns = {row["name"] for row in conn.execute("PRAGMA table_info(care_sessions)")}
                    indexes = {row["name"] for row in conn.execute("PRAGMA index_list(care_sessions)")}
                    row = conn.execute("SELECT * FROM care_sessions WHERE id = 'old1'").fetchone()
        self.assertIn("pinned_at", columns)
        self.assertIn("archived_at", columns)
        self.assertIn("idx_care_session_user_state", indexes)
        self.assertIn("idx_care_session_guest_state", indexes)
        self.assertEqual(row["title"], "旧记录")
        self.assertIsNone(row["pinned_at"])
        self.assertIsNone(row["archived_at"])


if __name__ == "__main__":
    unittest.main()
