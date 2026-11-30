"""儿童视力规划 HTTP 回归：确认、幂等、跨账号与规则窗口。

对照 docs/业务拓展/儿童视力规划接口.md 的「接口验收」。全部离线运行，
用虚构资料，不触网、不读写仓库里的 ocupanel.db。
"""

import unittest
from dataclasses import replace
from datetime import date, timedelta
from unittest.mock import patch

import support

from fastapi.testclient import TestClient

import main
from core import config
from modules.eye_records.follow_up import plan_rules

CHILD_ROOT = "/api/eye-records/children"
ROOT = "/api/child-vision"
TEMPLATE = "school_age_annual"

EXAM = {
    "request_id": "c" * 32,
    "project": "refraction",
    "source": "clinic",
    "source_name": "示例门诊",
    "exam_date": "2026-11-20",
    "source_text": "散瞳验光：右眼球镜 -0.50 D。3 个月后复查眼轴。",
    "review": "confirmed",
    "unit": "D",
    "cycloplegia": "yes",
    "eyes": {"right": {"sphere": "-0.50"}},
}


class ChildVisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(support.temp_database())
        self.enterContext(support.offline_services())
        self.enterContext(patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", True))
        self.enterContext(patch.object(config, "CHILD_VISION_PLAN_COLLECTION_ENABLED", True))
        self.client = TestClient(main.app)
        self.first = self.headers("first-guardian")
        self.second = self.headers("second-guardian")

    # -- 夹具 --------------------------------------------------------------
    def headers(self, name: str) -> dict[str, str]:
        return {"Authorization": "Bearer " + support.make_user(name)["token"]}

    def child(self, headers: dict[str, str], nickname: str = "小满", request_id: str = "a" * 32) -> str:
        response = self.client.post(
            CHILD_ROOT, headers=headers,
            json={"request_id": request_id, "nickname": nickname, "guardian_consent": True},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def exam(self, child_id: str, headers: dict[str, str] | None = None, **fields) -> dict:
        response = self.client.post(
            f"{CHILD_ROOT}/{child_id}/exams", headers=headers or self.first, json=EXAM | fields,
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def create(
        self,
        child_id: str,
        headers: dict[str, str] | None = None,
        *,
        exam_ids: list[str],
        advice: list[dict] | None = None,
        request_id: str = "1" * 32,
        template: str = TEMPLATE,
    ):
        payload = {
            "request_id": request_id,
            "consent": {
                "role": "guardian",
                "notice_version": "child-vision-plan-v1",
                "confirmed": True,
            },
            "basis": {"exam_ids": exam_ids, "advice": advice or [], "template_key": template},
        }
        return self.client.post(
            f"{ROOT}/children/{child_id}/plans", headers=headers or self.first, json=payload,
        )

    def activate(self, plan: dict, headers: dict[str, str] | None = None):
        milestones = [
            {"id": item["id"], "confirmed": True}
            for item in plan["milestones"]
            if item["status"] == "pending"
        ]
        return self.client.patch(
            f"{ROOT}/plans/{plan['id']}", headers=headers or self.first,
            json={"expected_revision": plan["revision"], "action": "activate", "milestones": milestones},
        )

    def active_plan(self, advice_quote: str = "3 个月后复查眼轴", **exam_fields) -> dict:
        child = self.child(self.first)
        visit = self.exam(child, **exam_fields)
        response = self.create(
            child, exam_ids=[visit["id"]],
            advice=[{"exam_id": visit["id"], "quote": advice_quote, "source": "clinic"}],
        )
        self.assertEqual(response.status_code, 201, response.text)
        plan = response.json()
        activated = self.activate(plan)
        self.assertEqual(activated.status_code, 200, activated.text)
        return activated.json()

    # -- 用例 --------------------------------------------------------------
    def test_advice_date_becomes_milestone_and_needs_confirmation(self) -> None:
        child = self.child(self.first)
        visit = self.exam(child)
        response = self.create(
            child, exam_ids=[visit["id"]],
            advice=[{"exam_id": visit["id"], "quote": "3 个月后复查眼轴", "source": "clinic"}],
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["Location"], f"/api/child-vision/plans/{response.json()['id']}")

        plan = response.json()
        self.assertEqual(plan["status"], "draft")
        milestone = plan["milestones"][0]
        self.assertEqual(milestone["due_start"], "2027-02-20")
        self.assertEqual(milestone["basis_kind"], "advice")
        self.assertFalse(milestone["confirmed"])

        refused = self.client.patch(
            f"{ROOT}/plans/{plan['id']}", headers=self.first,
            json={"expected_revision": plan["revision"], "action": "activate"},
        )
        self.assertEqual(refused.status_code, 422, refused.text)

        activated = self.activate(plan)
        self.assertEqual(activated.status_code, 200, activated.text)
        self.assertEqual(activated.json()["status"], "active")
        self.assertEqual(activated.json()["revision"], 2)
        self.assertTrue(activated.json()["milestones"][0]["confirmed"])

    def test_pending_rule_template_gives_no_dates(self) -> None:
        child = self.child(self.first)
        visit = self.exam(child)
        response = self.create(child, exam_ids=[visit["id"]])
        self.assertEqual(response.status_code, 201, response.text)
        milestone = response.json()["milestones"][0]
        self.assertIsNone(milestone["due_start"])
        self.assertIsNone(milestone["due_end"])
        self.assertEqual(milestone["date_note"], "按接诊机构安排")
        self.assertEqual(milestone["basis_kind"], "rule")
        self.assertIn("school_age_annual", milestone["basis_ref"])

    def test_laterality_conflict_cannot_be_basis(self) -> None:
        child = self.child(self.first)
        visit = self.exam(
            child, review="laterality_conflict", eyes={}, source_text="左右眼数值抄写有冲突，待核对",
        )
        response = self.create(child, exam_ids=[visit["id"]])
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("眼别", response.json()["detail"])

    def test_idempotent_create_conflict_and_deleted_tombstone(self) -> None:
        child = self.child(self.first)
        visit = self.exam(child)
        first = self.create(child, exam_ids=[visit["id"]], request_id="2" * 32)
        self.assertEqual(first.status_code, 201, first.text)
        again = self.create(child, exam_ids=[visit["id"]], request_id="2" * 32)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["id"], first.json()["id"])

        other = self.create(child, exam_ids=[visit["id"]], request_id="2" * 32, template="clinic_followup_generic")
        self.assertEqual(other.status_code, 409, other.text)

        removed = self.client.delete(f"{ROOT}/plans/{first.json()['id']}", headers=self.first)
        self.assertEqual(removed.status_code, 204, removed.text)
        gone = self.create(child, exam_ids=[visit["id"]], request_id="2" * 32)
        self.assertEqual(gone.status_code, 410, gone.text)

    def test_cross_account_and_anonymous_are_404(self) -> None:
        child = self.child(self.first)
        visit = self.exam(child)
        plan = self.create(child, exam_ids=[visit["id"]]).json()

        self.assertEqual(self.client.get(f"{ROOT}/plans/{plan['id']}", headers=self.second).status_code, 404)
        self.assertEqual(
            self.client.get(f"{ROOT}/children/{child}/plans", headers=self.second).status_code, 404,
        )
        self.assertEqual(self.client.get(f"{ROOT}/plans/{plan['id']}").status_code, 401)
        self.assertEqual(
            self.client.get(f"{ROOT}/children/{child}/plans", headers={"X-Patient-Key": "guest"}).status_code, 401,
        )

    def test_anchor_outside_rule_window_is_rejected(self) -> None:
        reviewed = replace(
            plan_rules.templates()[TEMPLATE], min_days=90, max_days=180, pending_review=False,
        )
        with patch.object(plan_rules, "TEMPLATES", (reviewed,)):
            child = self.child(self.first)
            visit = self.exam(child)
            plan = self.create(child, exam_ids=[visit["id"]]).json()
            milestone = plan["milestones"][0]
            self.assertEqual(milestone["due_start"], (date.today() + timedelta(days=90)).isoformat())
            self.assertEqual(milestone["due_end"], (date.today() + timedelta(days=180)).isoformat())

            too_late = date.today() + timedelta(days=300)
            refused = self.client.patch(
                f"{ROOT}/plans/{plan['id']}", headers=self.first,
                json={
                    "expected_revision": plan["revision"], "action": "adjust",
                    "milestones": [{"id": milestone["id"], "due_end": too_late.isoformat()}],
                },
            )
            self.assertEqual(refused.status_code, 422, refused.text)

    def test_complete_requires_same_child_exam_and_is_final(self) -> None:
        plan = self.active_plan()
        milestone = plan["milestones"][0]

        other_child = self.child(self.first, "小雨", "b" * 32)
        foreign = self.exam(other_child, request_id="d" * 32)
        refused = self.client.post(
            f"{ROOT}/plans/{plan['id']}/milestones/{milestone['id']}/complete",
            headers=self.first, json={"exam_id": foreign["id"], "completed_on": "2027-02-20"},
        )
        self.assertEqual(refused.status_code, 422, refused.text)

        own = self.exam(other_child, request_id="e" * 32)
        # 同孩子的记录才能挂进去
        done = self.client.post(
            f"{ROOT}/plans/{plan['id']}/milestones/{milestone['id']}/complete",
            headers=self.first, json={"exam_id": own["id"], "completed_on": "2027-02-20"},
        )
        self.assertEqual(done.status_code, 422, done.text)  # own 属于另一个孩子

        same_child_exam = self.exam(plan["child_id"], request_id="f" * 32)
        done = self.client.post(
            f"{ROOT}/plans/{plan['id']}/milestones/{milestone['id']}/complete",
            headers=self.first, json={"exam_id": same_child_exam["id"], "completed_on": "2027-02-20"},
        )
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["milestones"][0]["status"], "done")
        self.assertFalse(done.json()["milestones"][0]["outside_window"])

        again = self.client.post(
            f"{ROOT}/plans/{plan['id']}/milestones/{milestone['id']}/complete",
            headers=self.first, json={"exam_id": same_child_exam["id"], "completed_on": "2027-02-20"},
        )
        self.assertEqual(again.status_code, 409, again.text)

    def test_revision_conflict(self) -> None:
        plan = self.active_plan()
        revision = plan["revision"]
        body = {"expected_revision": revision, "action": "pause"}
        first = self.client.patch(f"{ROOT}/plans/{plan['id']}", headers=self.first, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.patch(f"{ROOT}/plans/{plan['id']}", headers=self.first, json=body)
        self.assertEqual(second.status_code, 409, second.text)

    def test_skip_other_requires_note_and_keeps_plan_active(self) -> None:
        plan = self.active_plan()
        milestone = plan["milestones"][0]
        refused = self.client.post(
            f"{ROOT}/plans/{plan['id']}/milestones/{milestone['id']}/skip",
            headers=self.first, json={"reason": "other"},
        )
        self.assertEqual(refused.status_code, 422, refused.text)

        skipped = self.client.post(
            f"{ROOT}/plans/{plan['id']}/milestones/{milestone['id']}/skip",
            headers=self.first, json={"reason": "no_time", "note": "出差"},
        )
        self.assertEqual(skipped.status_code, 200, skipped.text)
        self.assertEqual(skipped.json()["status"], "active")
        self.assertEqual(skipped.json()["milestones"][0]["status"], "skipped")

    def test_deleted_exam_marks_basis_missing_without_moving_dates(self) -> None:
        child = self.child(self.first)
        visit = self.exam(child)
        plan = self.create(
            child, exam_ids=[visit["id"]],
            advice=[{"exam_id": visit["id"], "quote": "3 个月后复查眼轴", "source": "clinic"}],
        ).json()
        removed = self.client.delete(f"{CHILD_ROOT}/{child}/exams/{visit['id']}", headers=self.first)
        self.assertEqual(removed.status_code, 204, removed.text)

        detail = self.client.get(f"{ROOT}/plans/{plan['id']}", headers=self.first).json()
        milestone = detail["milestones"][0]
        self.assertTrue(milestone["basis_missing"])
        self.assertEqual(milestone["due_start"], "2027-02-20")
        self.assertEqual(milestone["status"], "pending")

    def test_collection_switch_blocks_writes_but_not_reading(self) -> None:
        plan = self.active_plan()
        with patch.object(config, "CHILD_VISION_PLAN_COLLECTION_ENABLED", False):
            child = self.child(self.first, "小禾", "c" * 32)
            self.assertEqual(
                self.create(
                    child, exam_ids=[plan["milestones"][0]["bring"][0]["exam_id"]], request_id="9" * 32,
                ).status_code,
                503,
            )
            self.assertEqual(self.client.get(f"{ROOT}/plans/{plan['id']}", headers=self.first).status_code, 200)
            printed = self.client.post(f"{ROOT}/plans/{plan['id']}/print", headers=self.first, json={})
            self.assertEqual(printed.status_code, 200, printed.text)
            self.assertEqual(printed.json()["child_nickname"], "小满")
            self.assertEqual(
                self.client.get(f"{ROOT}/availability", headers=self.first).json()["collection_enabled"], False,
            )

    def test_reminders_report_overdue_for_active_plans(self) -> None:
        past = (date.today() - timedelta(days=100)).isoformat()
        plan = self.active_plan(advice_quote="1 个月后复查", exam_date=past)

        reminders = self.client.get(f"{ROOT}/reminders?window_days=30", headers=self.first)
        self.assertEqual(reminders.status_code, 200, reminders.text)
        body = reminders.json()
        self.assertEqual(body["overdue_count"], 1)
        self.assertEqual(body["items"][0]["plan_id"], plan["id"])
        self.assertEqual(body["items"][0]["state"], "overdue")

        other = self.client.get(f"{ROOT}/reminders", headers=self.second).json()
        self.assertEqual(other["items"], [])

    def test_rules_endpoint_marks_pending(self) -> None:
        body = self.client.get(f"{ROOT}/rules", headers=self.first).json()
        self.assertEqual(body["rule_version"], plan_rules.PLAN_RULE_VERSION)
        self.assertTrue(body["emergency_signals"])
        # 观察项的结论文案属于规则：前端只按答案选一条，不自己写去向。
        self.assertEqual(set(body["watch_verdicts"]), {"cleared", "reported"})
        self.assertTrue(body["watch_verdicts"]["reported"])
        self.assertEqual(body["watch_items"], plan_rules.watch_items())
        template = next(item for item in body["templates"] if item["key"] == TEMPLATE)
        self.assertTrue(template["window"]["pending_review"])
        self.assertIsNone(template["window"]["max_days"])

    def test_startup_registers_plan_tables(self) -> None:
        with TestClient(main.app) as client:
            self.assertEqual(client.get(f"{ROOT}/availability", headers=self.first).status_code, 200)
            self.assertEqual(client.get(f"{ROOT}/rules", headers=self.first).json()["rule_version"], plan_rules.PLAN_RULE_VERSION)

    def test_parse_advice_date_ignores_vague_wording(self) -> None:
        anchor = date(2026, 11, 20)
        self.assertEqual(plan_rules.parse_advice_date("3 个月后复查眼轴", anchor), date(2027, 2, 20))
        self.assertEqual(plan_rules.parse_advice_date("半年后复查", anchor), date(2027, 5, 20))
        self.assertEqual(plan_rules.parse_advice_date("2027 年 2 月 20 日复查", anchor), date(2027, 2, 20))
        self.assertIsNone(plan_rules.parse_advice_date("一个月内的变化不明显", anchor))
        self.assertIsNone(plan_rules.parse_advice_date("定期复查", anchor))
        self.assertIsNone(plan_rules.parse_advice_date("3 个月后复查", None))


if __name__ == "__main__":
    unittest.main()
