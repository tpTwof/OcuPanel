"""患者流程的离线回归：会话、追问、资料、提醒、摘要、导出与降级。

不加载向量模型、不调用真实模型：这些用例固定的是"软件契约"——分级不因模型
故障而丢失、访问控制不因匿名入口而松动、旧资料不能降级当前判断。
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import support

from core import config, db
from core.exceptions import ApplicationError
from modules.chat.services import assessment
from modules.chat import repository as repo, service
from modules.conversation import service as history_service
from modules.chat.utils import narrative
from modules.chat.schemas import (
    ContinueRequest, IntakeRequest, MaterialRequest, ReminderRequest,
)

ALL_NO = {
    "sudden": "no", "vision_loss": "no", "curtain": "no",
    "flashes": "no", "pain": "no", "trauma": "no",
}


class FakeClient:
    """固定回复的模型替身，用来验证"模型只写解释"。"""

    def __init__(self, text: str = '{"note_id":"next_step"}') -> None:
        self.text = text
        self.calls = 0

    def complete(self, *args, **kwargs) -> str:
        self.calls += 1
        return self.text


class FlowTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(support.temp_database())
        self.stack.enter_context(support.offline_services())

    def tearDown(self) -> None:
        self.stack.close()


class AnonymousFlowTests(FlowTestCase):
    async def test_intake_returns_card_and_guest_key(self) -> None:
        result = await service.start(IntakeRequest(text="看屏幕久了两眼有点干"), None)
        self.assertTrue(result["guest_key"])
        self.assertEqual(result["card"]["level"], "undetermined")
        self.assertTrue(result["card"]["ai_generated"])
        self.assertTrue(result["disclosure"])

    async def test_emergency_needs_no_account(self) -> None:
        result = await service.start(
            IntakeRequest(flags=["curtain"]), None,
        )
        self.assertEqual(result["card"]["level"], "emergency")
        self.assertEqual(result["card"]["timeframe"].startswith("现在"), True)
        self.assertEqual(result["questions"], [])

    async def test_guest_session_requires_the_key(self) -> None:
        result = await service.start(IntakeRequest(text="眼睛有点痒"), None)
        session_id = result["session"]["session_id"]
        with self.assertRaises(ApplicationError) as error:
            await history_service.detail(session_id, None, "not-the-key")
        self.assertEqual(error.exception.status_code, 404)
        # 不给 key 也同样当作不存在，不泄露会话是否存在
        with self.assertRaises(ApplicationError):
            await history_service.detail(session_id, None, None)

    async def test_answers_upgrade_the_card_and_keep_versions(self) -> None:
        first = await service.start(IntakeRequest(text="看屏幕久了两眼有点干"), None)
        session_id = first["session"]["session_id"]
        key = first["guest_key"]
        second = await service.continue_session(
            session_id, ContinueRequest(answers=ALL_NO), None, key,
        )
        self.assertEqual(second["card"]["level"], "self_care")
        self.assertEqual(second["card"]["version"], first["card"]["version"] + 1)
        detail = await history_service.detail(session_id, None, key)
        self.assertEqual(len(detail["cards"]), 2)
        self.assertEqual(detail["latest_card"]["level"], "self_care")

    async def test_empty_input_is_rejected(self) -> None:
        with self.assertRaises(ApplicationError) as error:
            await service.start(IntakeRequest(), None)
        self.assertEqual(error.exception.status_code, 400)

    async def test_delete_removes_every_record(self) -> None:
        result = await service.start(IntakeRequest(text="眼睛有点痒"), None)
        session_id = result["session"]["session_id"]
        key = result["guest_key"]
        await history_service.remove(session_id, None, key)
        self.assertEqual(repo.list_facts(session_id), [])
        with self.assertRaises(ApplicationError):
            await history_service.detail(session_id, None, key)


class AccountFlowTests(FlowTestCase):
    async def test_intake_creates_conversation_and_transcript(self) -> None:
        account = support.make_user()
        result = await service.start(
            IntakeRequest(text="看屏幕久了眼睛干"), account["user"],
        )
        self.assertIsNotNone(result["session"]["conversation_id"])
        self.assertIsNone(result["guest_key"])
        detail = await history_service.detail(result["session"]["session_id"], account["user"], None)
        self.assertGreaterEqual(len(detail["transcript"]), 2)
        self.assertEqual(detail["transcript"][-1]["meta"]["kind"], "care_card")

    async def test_transcript_records_only_the_new_turn(self) -> None:
        account = support.make_user("transcript-user")
        created = await service.start(
            IntakeRequest(text="看屏幕久了眼睛干"), account["user"],
        )
        session_id = created["session"]["session_id"]
        await service.continue_session(
            session_id, ContinueRequest(answers=ALL_NO), account["user"], None,
        )
        detail = await history_service.detail(session_id, account["user"], None)
        user_messages = [
            item["content"] for item in detail["transcript"] if item["role"] == "user"
        ]
        self.assertEqual(user_messages[0], "看屏幕久了眼睛干")
        # 第二轮只记这一轮补充的内容，不把整段主诉再写一遍
        self.assertIn("回答追问", user_messages[1])
        self.assertNotIn("看屏幕久了眼睛干", user_messages[1])

    async def test_history_lists_only_own_sessions(self) -> None:
        owner = support.make_user("owner")
        other = support.make_user("other")
        await service.start(IntakeRequest(text="眼睛干"), owner["user"])
        await service.start(IntakeRequest(text="眼睛痒"), other["user"])
        history = await history_service.history(owner["user"])
        self.assertEqual(len(history["items"]), 1)

    async def test_other_account_cannot_read_the_session(self) -> None:
        owner = support.make_user("owner-two")
        other = support.make_user("other-two")
        created = await service.start(IntakeRequest(text="眼睛干"), owner["user"])
        with self.assertRaises(ApplicationError) as error:
            await history_service.detail(created["session"]["session_id"], other["user"], None)
        self.assertEqual(error.exception.status_code, 404)

    async def test_export_contains_own_records_only(self) -> None:
        owner = support.make_user("export-owner")
        await service.start(IntakeRequest(text="眼睛干"), owner["user"])
        exported = await history_service.export_all(owner["user"])
        self.assertEqual(len(exported["sessions"]), 1)
        self.assertTrue(exported["ai_generated"])
        self.assertIn("disclosure", exported)


class EmergencyDeliveryTests(FlowTestCase):
    async def test_emergency_never_calls_the_model(self) -> None:
        client = FakeClient()
        with patch.object(assessment, "platform_client", return_value=client):
            result = await service.start(IntakeRequest(flags=["curtain"]), None)
        self.assertEqual(result["card"]["level"], "emergency")
        self.assertEqual(client.calls, 0)
        self.assertEqual(result["card"]["narrative_source"], "template")
        self.assertFalse(result["degraded"])

    async def test_model_explains_non_emergency_cards(self) -> None:
        client = FakeClient()
        with patch.object(assessment, "platform_client", return_value=client), patch.object(
            config, "RAG_ENABLED", False,
        ):
            result = await service.start(IntakeRequest(text="眼睛有点痒"), None)
        self.assertEqual(result["card"]["narrative_source"], "model")
        self.assertEqual(client.calls, 1)

    async def test_model_failure_keeps_a_complete_card(self) -> None:
        class Broken:
            def complete(self, *args, **kwargs):
                raise RuntimeError("model down")

        with patch.object(assessment, "platform_client", return_value=Broken()):
            result = await service.start(IntakeRequest(text="眼睛有点痒"), None)
        self.assertEqual(result["card"]["level"], "undetermined")
        self.assertEqual(result["card"]["narrative_source"], "template")
        self.assertTrue(result["card"]["degraded"])
        self.assertTrue(result["card"]["self_actions"])


class NarrativeGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        from modules.chat.utils import signals, triage

        self.extracted = signals.extract("看屏幕久了眼睛干", ALL_NO)
        self.decision = triage.decide(self.extracted, generated_at="now")

    def check(self, text: str) -> str | None:
        return narrative.verify_explanation(
            text, decision=self.decision, max_chars=config.PATIENT_NARRATIVE_MAX_CHARS,
        )

    def test_accepts_only_known_note_for_current_decision(self) -> None:
        self.assertEqual(
            self.check('{"note_id":"next_step"}'),
            self.decision.rationale + narrative.NOTES["next_step"],
        )
        self.assertIsNone(self.check('{"note_id":["next_step"]}'))
        self.assertIsNone(self.check('{"note_id":"next_step","source":"伪造来源"}'))

    def test_rejects_diagnosis_and_prescription(self) -> None:
        self.assertIsNone(self.check("你这是确诊为干眼症，我给你开点药。"))
        self.assertIsNone(self.check("建议停药，换一种眼药水。"))

    def test_rejects_numbers_that_are_not_in_the_rules(self) -> None:
        self.assertIsNone(self.check("每天用 7 次人工泪液，连续 99 天。"))

    def test_rejects_level_contradiction(self) -> None:
        self.assertIsNone(self.check("不用担心，在家观察就行。"))

    def test_rejects_oversized_output(self) -> None:
        self.assertIsNone(self.check("好" * (config.PATIENT_NARRATIVE_MAX_CHARS + 1)))


class MaterialTests(FlowTestCase):
    async def test_material_only_intake_creates_one_card(self) -> None:
        # 「读检查单」入口允许只有资料、还没有症状描述。
        result = await service.start(
            IntakeRequest(material_text="左眼 眼压 21 mmHg"), None,
        )
        self.assertEqual(result["card"]["level"], "undetermined")
        self.assertIn("material_analysis", result)
        detail = await history_service.detail(
            result["session"]["session_id"], None, result["guest_key"],
        )
        self.assertEqual(len(detail["cards"]), 1)
        self.assertEqual(len(detail["materials"]), 1)

    async def test_quotes_lines_and_flags_missing_units(self) -> None:
        created = await service.start(IntakeRequest(text="眼睛干"), None)
        key = created["guest_key"]
        result = await service.add_material(
            created["session"]["session_id"],
            MaterialRequest(text="左眼 眼压 21 mmHg\n右眼 眼压 18"),
            None, key,
        )
        analysis = result["material_analysis"]
        self.assertEqual(len(analysis["quotes"]), 2)
        self.assertTrue(any("单位" in item for item in analysis["missing"]))
        self.assertIn("只代表读到了这些文字", analysis["note"])

    async def test_dates_are_not_mistaken_for_missing_units(self) -> None:
        created = await service.start(IntakeRequest(text="眼睛干"), None)
        result = await service.add_material(
            created["session"]["session_id"],
            MaterialRequest(text="2026-11-27 左眼 眼压 21 mmHg"),
            None, created["guest_key"],
        )
        self.assertEqual(result["material_analysis"]["missing"], [])

    async def test_summary_reads_onset_in_plain_words(self) -> None:
        created = await service.start(
            IntakeRequest(text="刚才右眼突然看不清"), None,
        )
        summary = await service.summary(
            created["session"]["session_id"], None, created["guest_key"],
        )
        self.assertIn("突然", summary["summary"]["onset"])

    async def test_single_eye_report_conflicts_with_other_eye_complaint(self) -> None:
        created = await service.start(IntakeRequest(text="右眼突然看不清"), None)
        key = created["guest_key"]
        result = await service.add_material(
            created["session"]["session_id"],
            MaterialRequest(text="左眼 眼压 21 mmHg"),
            None, key,
        )
        self.assertTrue(result["material_analysis"]["conflict"])
        facts = repo.list_facts(created["session"]["session_id"])
        self.assertTrue(any(f["confirm_status"] == "conflict" for f in facts))
        self.assertEqual(result["card"]["level"], "emergency")

    async def test_material_facts_carry_source_positions(self) -> None:
        created = await service.start(IntakeRequest(text="眼睛干"), None)
        key = created["guest_key"]
        await service.add_material(
            created["session"]["session_id"],
            MaterialRequest(text="左眼 眼压 21 mmHg"),
            None, key,
        )
        facts = repo.list_facts(created["session"]["session_id"])
        quoted = [f for f in facts if f["source_type"] == "document_quote"]
        self.assertTrue(quoted)
        self.assertTrue(all("第 1 行" in f["source_ref"] for f in quoted))


class ReminderTests(FlowTestCase):
    async def test_ambiguous_medication_is_refused(self) -> None:
        created = await service.start(IntakeRequest(text="眼睛干"), None)
        with self.assertRaises(ApplicationError) as error:
            await service.add_reminder(
                created["session"]["session_id"],
                ReminderRequest(due_text="每天一次", source_kind="patient_plan",
                                source_text="自行加量"),
                None, created["guest_key"],
            )
        self.assertEqual(error.exception.status_code, 409)

    async def test_original_order_requires_source_text(self) -> None:
        created = await service.start(IntakeRequest(text="眼睛干"), None)
        with self.assertRaises(ApplicationError) as error:
            await service.add_reminder(
                created["session"]["session_id"],
                ReminderRequest(due_text="下周三复查", source_kind="original_order"),
                None, created["guest_key"],
            )
        self.assertEqual(error.exception.status_code, 400)

    async def test_chat_plan_is_saved_with_disclaimer(self) -> None:
        created = await service.start(IntakeRequest(text="眼睛干"), None)
        result = await service.add_reminder(
            created["session"]["session_id"],
            ReminderRequest(due_text="三个月后复查", source_kind="patient_plan"),
            None, created["guest_key"],
        )
        self.assertIn("不代表已接诊", result["note"])
        self.assertEqual(result["reminder"]["due_text"], "三个月后复查")


class SummaryTests(FlowTestCase):
    async def test_summary_is_marked_ai_generated_and_lists_limits(self) -> None:
        created = await service.start(IntakeRequest(text="右眼突然看不清"), None)
        result = await service.summary(
            created["session"]["session_id"], None, created["guest_key"],
        )
        payload = result["summary"]
        self.assertTrue(payload["ai_generated"])
        self.assertIn("不是医学诊断", payload["disclosure"])
        self.assertTrue(any("人工接诊" in item for item in payload["limits"]))
        self.assertEqual(payload["card"]["level"], "emergency")


class RetentionTests(FlowTestCase):
    async def test_guest_sessions_expire(self) -> None:
        await service.start(IntakeRequest(text="眼睛干"), None)
        self.assertEqual(repo.purge_guest_sessions(30), 0)
        with patch.object(db, "now", return_value=db.now() + 31 * 86400):
            self.assertEqual(repo.purge_guest_sessions(30), 1)


class StaticGuideTests(unittest.TestCase):
    def test_guide_needs_no_configuration(self) -> None:
        with support.offline_services():
            guide = service.safety_guide()
        self.assertGreaterEqual(len(guide["guide"]), 5)
        self.assertTrue(guide["rules_version"])
        self.assertTrue(any("急诊" in item["action"] for item in guide["guide"]))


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
