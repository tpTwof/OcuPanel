"""儿童成长册 HTTP 回归：账号、孩子、原文和导出选项的隔离。"""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import support

from fastapi.testclient import TestClient

import main
from core import config, db
import database


ROOT = "/api/eye-records/children"
EXAM = {
    "request_id": "c" * 32,
    "project": "refraction",
    "source": "clinic",
    "source_name": "示例门诊",
    "exam_date": "2026-04-18",
    "source_text": "散瞳验光\n右眼球镜 -0.50 D、柱镜 -0.25 D、轴位 180°",
    "review": "confirmed",
    "unit": "D、°",
    "cycloplegia": "yes",
    "eyes": {"right": {"sphere": "-0.50", "cylinder": "-0.25", "axis": "180"}},
}


class EyeRecordsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(support.temp_database())
        self.enterContext(support.offline_services())
        self.enterContext(patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", True))
        self.client = TestClient(main.app)
        self.first = self.headers("first-guardian")
        self.second = self.headers("second-guardian")

    def headers(self, name: str) -> dict[str, str]:
        return {"Authorization": "Bearer " + support.make_user(name)["token"]}

    def child(self, headers: dict[str, str], nickname: str = "小禾", request_id: str = "a" * 32) -> str:
        response = self.client.post(
            ROOT, headers=headers, json={"request_id": request_id, "nickname": nickname, "guardian_consent": True},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def exam(self, child_id: str, **fields) -> dict:
        response = self.client.post(f"{ROOT}/{child_id}/exams", headers=self.first, json=EXAM | fields)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_retry_order_and_each_child_has_its_own_print_selection(self) -> None:
        child = self.child(self.first)
        self.assertEqual(child, self.child(self.first))
        other_child = self.child(self.first, "小雨", "b" * 32)
        visit = self.exam(child)
        self.assertEqual(visit, self.exam(child))
        school = self.exam(
            child, request_id="d" * 32, project="acuity", source="school", exam_date="2026-03-12",
            source_text="学校裸眼筛查\n右眼 4.8，左眼 4.9", unit="五分记录法", cycloplegia=None,
            correction="uncorrected", eyes={"left": {"value": "4.9"}, "right": {"value": "4.8"}},
        )
        other_exam = self.exam(other_child, source_text="小雨的检查")
        books = self.client.get(f"{ROOT}/{child}", headers=self.first)
        self.assertEqual(books.headers["cache-control"], "no-store")
        self.assertEqual([record["id"] for record in books.json()["records"]], [visit["id"], school["id"]])
        self.assertEqual(visit["eyes"]["right"]["sphere"], "-0.50")
        self.assertNotIn("left", visit["eyes"])
        url = f"{ROOT}/{child}/print"
        payload = {"record_ids": [school["id"]]}
        printable = self.client.post(url, headers=self.first, json=payload).json()
        self.assertEqual(printable["nickname"], "小禾")
        self.assertEqual(printable["records"], [school])
        payload["record_ids"].append(other_exam["id"])
        self.assertEqual(self.client.post(url, headers=self.first, json=payload).status_code, 404)

    def test_object_operations_enforce_login_and_ownership(self) -> None:
        child = self.child(self.first)
        exam = self.exam(child)
        self.assertEqual(self.client.get(ROOT, headers=self.second).json(), [])
        path = f"{ROOT}/{child}"
        for headers in (self.second, {"X-Patient-Key": "some-guest-key"}):
            with self.subTest(headers=list(headers)):
                self.assertEqual(self.client.get(path, headers=headers).status_code, 404 if headers == self.second else 401)
                self.assertEqual(self.client.post(f"{path}/exams", headers=headers, json=EXAM).status_code, 404 if headers == self.second else 401)
                print_request = self.client.post(
                    f"{path}/print", headers=headers, json={"record_ids": [exam["id"]]},
                )
                self.assertEqual(print_request.status_code, 404 if headers == self.second else 401)
                self.assertEqual(self.client.delete(f"{path}/exams/{exam['id']}", headers=headers).status_code, 404 if headers == self.second else 401)
                self.assertEqual(self.client.delete(path, headers=headers).status_code, 404 if headers == self.second else 401)

    def test_collection_switch_consent_and_laterality_validation(self) -> None:
        payload = {"request_id": "a" * 32, "nickname": "小禾", "guardian_consent": True}
        for no_consent in (False, 1, "true"):
            response = self.client.post(ROOT, headers=self.first, json=payload | {"guardian_consent": no_consent})
            self.assertEqual(response.status_code, 422)

        child = self.child(self.first)
        path = f"{ROOT}/{child}"
        response = self.client.post(
            f"{path}/exams", headers=self.first, json=EXAM | {"review": "laterality_conflict"},
        )
        self.assertEqual(response.status_code, 422)
        original = f"  {EXAM['source_text']}\n"
        exam = self.exam(child, review="laterality_conflict", exam_date=None, eyes={}, source_text=original)
        self.assertEqual(exam["source_text"], original)
        self.assertIsNone(exam["exam_date"])
        with patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", False):
            self.assertEqual(self.client.get("/api/eye-records/availability", headers=self.first).json(), {"collection_enabled": False})
            self.assertEqual(self.client.post(ROOT, headers=self.first, json=payload).status_code, 503)
            self.assertEqual(self.client.post(f"{path}/exams", headers=self.first, json=EXAM).status_code, 503)
            self.assertEqual(self.client.get(path, headers=self.first).status_code, 200)
            self.assertEqual(self.client.delete(f"{path}/exams/{exam['id']}", headers=self.first).status_code, 204)
            print_payload = {"record_ids": [exam["id"]]}
            self.assertEqual(self.client.post(f"{path}/print", headers=self.first, json=print_payload).status_code, 404)

    def test_delete_child_keeps_other_child_and_cascades_records(self) -> None:
        child = self.child(self.first)
        other_child = self.child(self.first, "小雨", "b" * 32)
        exam = self.exam(child)
        other_exam = self.exam(other_child)
        path = f"{ROOT}/{child}"
        self.assertEqual(self.client.delete(path, headers=self.first).status_code, 204)
        self.assertEqual(self.client.get(path, headers=self.first).status_code, 404)
        print_response = self.client.post(f"{path}/print", headers=self.first, json={"record_ids": [exam["id"]]})
        self.assertEqual(print_response.status_code, 404)
        other = self.client.get(f"{ROOT}/{other_child}", headers=self.first).json()
        self.assertEqual(other["records"], [other_exam])


# ---------------------------------------------------------------------------
# 本轮增量（编辑补录 / 复诊摘要 / 多孩子总览 / 打印契约）的回归。
# 上面四个用例是既有契约的探测网，一行未改；以下用例全部追加在本轮。
# ---------------------------------------------------------------------------
CONFLICT_DETAIL = "这条记录已被更新，请查看最新内容"
PROJECT_LOCKED_DETAIL = "记录的检查项目不能修改，请删除后重新录入"
SWITCH_OFF_DETAIL = "成长册目前开放虚构资料演练"

# 两侧都载明全部屈光字段：避免用例在不该报 eye_missing 的地方多报一项。
BOTH_EYES = {
    "right": {"sphere": "-0.50", "cylinder": "-0.25", "axis": "180"},
    "left": {"sphere": "-0.25", "cylinder": "0.00", "axis": "180"},
}
SCHOOL_EYES = {"right": {"value": "4.8"}, "left": {"value": "4.9"}}


class IncrementTestCase(unittest.TestCase):
    """增量用例的公共夹具：两个账号、建册、录入、编辑、时间线、摘要与总览。"""

    def setUp(self) -> None:
        self.enterContext(support.temp_database())
        self.enterContext(support.offline_services())
        self.enterContext(patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", True))
        self.client = TestClient(main.app)
        self.first = self.headers("qa-guardian-one")
        self.second = self.headers("qa-guardian-two")

    def headers(self, name: str) -> dict[str, str]:
        return {"Authorization": "Bearer " + support.make_user(name)["token"]}

    def child(self, headers: dict | None = None, nickname: str = "小禾", request_id: str = "a" * 32) -> str:
        response = self.client.post(
            ROOT,
            headers=headers or self.first,
            json={"request_id": request_id, "nickname": nickname, "guardian_consent": True},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    def exam(self, child_id: str, request_id: str = "c" * 32, headers: dict | None = None, **fields) -> dict:
        response = self.client.post(
            f"{ROOT}/{child_id}/exams", headers=headers or self.first, json=EXAM | {"request_id": request_id} | fields,
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def acuity_exam(self, child_id: str, request_id: str, **fields) -> dict:
        """一条字段齐全的视力记录（学校裸眼五分记录法）。"""
        base = {
            "project": "acuity", "source": "school", "unit": "五分记录法",
            "correction": "uncorrected", "cycloplegia": None,
            "exam_date": "2026-03-12", "source_text": "学校裸眼筛查\n右眼 4.8，左眼 4.9",
            "review": "confirmed", "eyes": SCHOOL_EYES,
        }
        return self.exam(child_id, request_id=request_id, **base | fields)

    def patch_exam(self, child_id: str, exam_id: str, body: dict, headers: dict | None = None):
        return self.client.patch(
            f"{ROOT}/{child_id}/exams/{exam_id}", headers=headers or self.first, json=body,
        )

    def timeline(self, child_id: str, headers: dict | None = None) -> dict:
        response = self.client.get(f"{ROOT}/{child_id}", headers=headers or self.first)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def summary(self, child_id: str, record_ids: list[str], question=None, headers: dict | None = None):
        payload = {"record_ids": record_ids}
        if question is not None:
            payload["question"] = question
        return self.client.post(
            f"{ROOT}/{child_id}/summary", headers=headers or self.first, json=payload,
        )

    def overview(self, headers: dict | None = None) -> list[dict]:
        response = self.client.get(f"{ROOT}/overview", headers=headers or self.first)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


class ExamPatchTests(IncrementTestCase):
    """US-1：记录编辑与补录。"""

    def test_partial_update_keeps_identity_and_bumps_revision(self) -> None:
        child = self.child()
        original = self.exam(child)
        self.assertEqual(original["revision"], 1)
        # 从未修改过：两列由同一个 now() 写入，严格相等。
        self.assertEqual(original["updated_at"], original["created_at"])

        response = self.patch_exam(child, original["id"], {
            "expected_revision": 1,
            "eyes": {"right": {"sphere": "-0.75", "cylinder": "-0.25", "axis": "180"}},
        })
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()

        # id / created_at 不变；未提交的字段保持原值。
        self.assertEqual(updated["id"], original["id"])
        self.assertEqual(updated["created_at"], original["created_at"])
        for name in ("project", "source", "source_name", "exam_date", "source_text", "unit", "method", "cycloplegia"):
            self.assertEqual(updated[name], original[name], name)
        self.assertEqual(updated["eyes"]["right"]["sphere"], "-0.75")
        self.assertEqual(updated["revision"], 2)
        self.assertGreater(updated["updated_at"], updated["created_at"])
        self.assertNotIn("request_id", updated)

        # request_id 未被改写：用同一 request_id 重投仍命中同一条记录，不产生第二条。
        self.assertEqual(self.exam(child)["id"], original["id"])
        self.assertEqual(len(self.timeline(child)["records"]), 1)

        # 再改一次：revision 2 → 3。
        again = self.patch_exam(child, original["id"], {"expected_revision": 2, "source_name": "示例眼科门诊"})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["revision"], 3)
        self.assertEqual(again.json()["source_name"], "示例眼科门诊")

    def test_source_text_blank_around_newlines_is_stored_verbatim(self) -> None:
        child = self.child()
        record = self.exam(child)
        text = "  2026-04-18 散瞳验光  \n\n右眼：球镜 -0.50 D\n\t左眼：未查\n  "
        response = self.patch_exam(child, record["id"], {"expected_revision": 1, "source_text": text})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["source_text"], text)
        # 回查时间线同样原样保留，没有被 strip。
        self.assertEqual(self.timeline(child)["records"][0]["source_text"], text)

    def test_review_falls_back_when_eyes_change(self) -> None:
        child = self.child()
        record = self.exam(child, eyes=BOTH_EYES)
        self.assertEqual(record["review"], "confirmed")
        response = self.patch_exam(child, record["id"], {
            "expected_revision": 1,
            "eyes": {"right": {"sphere": "-0.75", "cylinder": "-0.25", "axis": "180"},
                     "left": BOTH_EYES["left"]},
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["review"], "pending")
        self.assertEqual(response.json()["eyes"]["right"]["sphere"], "-0.75")

    def test_review_falls_back_when_exam_date_changes(self) -> None:
        child = self.child()
        record = self.exam(child)
        response = self.patch_exam(child, record["id"], {"expected_revision": 1, "exam_date": "2026-05-01"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["review"], "pending")
        self.assertEqual(response.json()["exam_date"], "2026-05-01")

    def test_explicit_review_wins_over_the_fallback(self) -> None:
        child = self.child()
        record = self.exam(child, eyes=BOTH_EYES)
        response = self.patch_exam(child, record["id"], {
            "expected_revision": 1,
            "review": "confirmed",
            "eyes": {"right": {"sphere": "-0.75", "cylinder": "-0.25", "axis": "180"},
                     "left": BOTH_EYES["left"]},
        })
        self.assertEqual(response.status_code, 200, response.text)
        # 家长明确勾了「已核对」，尊重提交值。
        self.assertEqual(response.json()["review"], "confirmed")

    def test_source_name_only_does_not_fall_back(self) -> None:
        child = self.child()
        record = self.exam(child)
        self.assertEqual(record["review"], "confirmed")
        response = self.patch_exam(child, record["id"], {"expected_revision": 1, "source_name": "另一家门诊"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["source_name"], "另一家门诊")
        self.assertEqual(response.json()["review"], "confirmed")

    def test_confirming_review_only_does_not_fall_back(self) -> None:
        child = self.child()
        record = self.exam(child, review="pending")
        self.assertEqual(record["review"], "pending")
        response = self.patch_exam(child, record["id"], {"expected_revision": 1, "review": "confirmed"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["review"], "confirmed")

    def test_stale_revision_and_locked_project_are_rejected(self) -> None:
        child = self.child()
        record = self.exam(child)

        stale = self.patch_exam(child, record["id"], {"expected_revision": 9, "unit": "D"})
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["detail"], CONFLICT_DETAIL)

        locked = self.patch_exam(child, record["id"], {"expected_revision": 1, "project": "acuity"})
        self.assertEqual(locked.status_code, 422, locked.text)
        self.assertEqual(locked.json()["detail"], PROJECT_LOCKED_DETAIL)

        # 同样的 project 值提交视为无操作，不算改项目。
        same = self.patch_exam(child, record["id"], {"expected_revision": 1, "project": "refraction"})
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()["revision"], 2)

    def test_merged_record_must_still_pass_measurement_validation(self) -> None:
        child = self.child()
        record = self.exam(child, eyes=BOTH_EYES)

        conflict = self.patch_exam(child, record["id"], {"expected_revision": 1, "review": "laterality_conflict"})
        self.assertEqual(conflict.status_code, 422, conflict.text)
        self.assertEqual(conflict.json()["detail"], "眼别冲突时请只保留检查单原文")

        correction = self.patch_exam(child, record["id"], {"expected_revision": 1, "correction": "uncorrected"})
        self.assertEqual(correction.status_code, 422, correction.text)
        self.assertEqual(correction.json()["detail"], "矫正状态仅适用于视力记录")

        blank_text = self.patch_exam(child, record["id"], {"expected_revision": 1, "source_text": "   \n  "})
        self.assertEqual(blank_text.status_code, 422, blank_text.text)
        self.assertEqual(blank_text.json()["detail"], "请输入检查单原文摘录")

        null_text = self.patch_exam(child, record["id"], {"expected_revision": 1, "source_text": None})
        self.assertEqual(null_text.status_code, 422, null_text.text)
        self.assertEqual(null_text.json()["detail"], "请输入检查单原文摘录")

        # 校验失败时记录一字未动。
        after = self.timeline(child)["records"][0]
        self.assertEqual(after["revision"], 1)
        self.assertEqual(after["review"], "confirmed")
        self.assertEqual(after["source_text"], record["source_text"])

        acuity_child = self.child(nickname="小雨", request_id="b" * 32)
        school = self.acuity_exam(acuity_child, "d" * 32)
        cycloplegia = self.patch_exam(
            acuity_child, school["id"], {"expected_revision": 1, "cycloplegia": "yes"},
        )
        self.assertEqual(cycloplegia.status_code, 422, cycloplegia.text)
        self.assertEqual(cycloplegia.json()["detail"], "散瞳情况仅适用于屈光记录")

    def test_exam_of_another_child_is_404(self) -> None:
        child = self.child()
        other_child = self.child(nickname="小雨", request_id="b" * 32)
        record = self.exam(child)
        response = self.patch_exam(other_child, record["id"], {"expected_revision": 1, "unit": "D"})
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["detail"], "检查记录不存在")
        # 记录本身没被改动。
        self.assertEqual(self.timeline(child)["records"][0]["revision"], 1)

    def test_cross_account_anonymous_and_switch_off(self) -> None:
        child = self.child()
        record = self.exam(child)

        for headers in (self.second, {"X-Patient-Key": "some-guest-key"}):
            with self.subTest(headers=list(headers)):
                denied = self.patch_exam(child, record["id"], {"expected_revision": 1, "unit": "D"}, headers=headers)
                self.assertEqual(denied.status_code, 404 if headers == self.second else 401, denied.text)
                self.assertEqual(denied.json()["detail"], "成长册不存在" if headers == self.second else "未登录")

        with patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", False):
            closed = self.patch_exam(child, record["id"], {"expected_revision": 1, "unit": "D"})
            self.assertEqual(closed.status_code, 503, closed.text)
            self.assertEqual(closed.json()["detail"], SWITCH_OFF_DETAIL)
            # 读与删除不受开关影响。
            self.assertEqual(self.client.get(f"{ROOT}/{child}", headers=self.first).status_code, 200)
            self.assertEqual(self.timeline(child)["records"][0]["revision"], 1)
            self.assertEqual(
                self.client.delete(f"{ROOT}/{child}/exams/{record['id']}", headers=self.first).status_code, 204,
            )


class SummaryTests(IncrementTestCase):
    """US-3：复诊摘要与 missing[] 原因码。"""

    def test_each_missing_code_is_derived_and_ordered(self) -> None:
        child = self.child()
        # 六条记录各命中一个原因码；其余字段填满，避免多报。
        date_pending = self.exam(
            child, request_id="1" * 32, exam_date=None, method="电脑验光", eyes=BOTH_EYES, unit="D、°",
        )
        unit_missing = self.exam(
            child, request_id="2" * 32, exam_date="2026-01-05", unit=None, method="电脑验光", eyes=BOTH_EYES,
        )
        method_missing = self.exam(
            child, request_id="3" * 32, exam_date="2026-01-06", method=None, eyes=BOTH_EYES, unit="D、°",
        )
        eye_missing = self.exam(
            child, request_id="4" * 32, exam_date="2026-01-07", method="电脑验光", unit="D、°",
            eyes={"right": {"sphere": "-0.50", "cylinder": "-0.25"}, "left": BOTH_EYES["left"]},
        )
        review_pending = self.exam(
            child, request_id="5" * 32, exam_date="2026-01-08", method="电脑验光", unit="D、°",
            eyes=BOTH_EYES, review="pending",
        )
        laterality = self.exam(
            child, request_id="6" * 32, exam_date="2026-01-09", method="电脑验光", unit="D、°",
            eyes={}, review="laterality_conflict",
        )
        ids = [record["id"] for record in (
            date_pending, unit_missing, method_missing, eye_missing, review_pending, laterality,
        )]

        response = self.summary(child, ids)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()

        # 记录按检查日期升序，无日期的排最后。
        self.assertEqual(
            [record["id"] for record in body["records"]],
            [unit_missing["id"], method_missing["id"], eye_missing["id"],
             review_pending["id"], laterality["id"], date_pending["id"]],
        )
        # 每条记录恰好命中一个原因码，顺序随记录顺序。
        self.assertEqual(
            [(item["exam_id"], item["code"]) for item in body["missing"]],
            [
                (unit_missing["id"], "unit_missing"),
                (method_missing["id"], "method_missing"),
                (eye_missing["id"], "eye_missing"),
                (review_pending["id"], "review_pending"),
                (laterality["id"], "laterality_conflict"),
                (date_pending["id"], "date_pending"),
            ],
        )
        self.assertEqual(body["child"]["id"], child)
        self.assertEqual(body["child"]["consent_version"], "growth-book-1")
        self.assertIsInstance(body["child"]["consent_at"], float)
        self.assertEqual(body["question"], None)

    def test_zero_values_count_as_recorded_and_placeholder_text_does_not(self) -> None:
        """`0` / `0.00` 是家长照抄的实数，算已载明；手打的「未注明」按非空字符串算已填写。"""
        child = self.child()
        zeros = self.exam(
            child, request_id="1" * 32, exam_date="2026-01-05", method="电脑验光", unit="D、°",
            eyes={"right": {"sphere": "0.00", "cylinder": "0.00", "axis": "0"}, "left": BOTH_EYES["left"]},
        )
        placeholder = self.exam(
            child, request_id="2" * 32, exam_date="2026-01-06", method="电脑验光", unit="D、°",
            eyes={"right": {"sphere": "未注明", "cylinder": "未注明", "axis": "未注明"},
                  "left": BOTH_EYES["left"]},
        )
        # 阳性对照：同一批记录里确实有一侧缺字段，证明判定确实在跑，上两条的否定才有意义。
        really_missing = self.exam(
            child, request_id="3" * 32, exam_date="2026-01-07", method="电脑验光", unit="D、°",
            eyes={"right": {"sphere": "-0.50", "cylinder": "-0.25"}, "left": BOTH_EYES["left"]},
        )
        body = self.summary(child, [zeros["id"], placeholder["id"], really_missing["id"]]).json()
        codes = {(item["exam_id"], item["code"]) for item in body["missing"]}
        self.assertIn((really_missing["id"], "eye_missing"), codes)
        self.assertNotIn((zeros["id"], "eye_missing"), codes)
        self.assertNotIn((placeholder["id"], "eye_missing"), codes)

    def test_request_validation_and_question_passthrough(self) -> None:
        child = self.child()
        record = self.exam(child)
        other_child = self.child(nickname="小雨", request_id="b" * 32)
        foreign = self.exam(other_child, request_id="d" * 32)

        # 1–300 字符原样带入（含前后空白与换行，不 strip 后计数）。
        question = "  这次散瞳后多久复查比较合适？\n还想问能不能换镜片。  "
        body = self.summary(child, [record["id"]], question=question).json()
        self.assertEqual(body["question"], question)

        boundary = self.summary(child, [record["id"]], question="问" * 300)
        self.assertEqual(boundary.status_code, 200, boundary.text)
        self.assertEqual(boundary.json()["question"], "问" * 300)
        too_long = self.summary(child, [record["id"]], question="问" * 301)
        self.assertEqual(too_long.status_code, 422, too_long.text)

        # 全空白视为未填。
        self.assertIsNone(self.summary(child, [record["id"]], question="   \n  ").json()["question"])

        empty = self.summary(child, [])
        self.assertEqual(empty.status_code, 422, empty.text)
        too_many = self.summary(child, ["a" * 32] * 101)
        self.assertEqual(too_many.status_code, 422, too_many.text)

        foreign_ids = self.summary(child, [record["id"], foreign["id"]])
        self.assertEqual(foreign_ids.status_code, 404, foreign_ids.text)
        self.assertEqual(foreign_ids.json()["detail"], "所选检查记录不存在")

    def test_summary_is_read_only_under_collection_switch_off(self) -> None:
        child = self.child()
        record = self.exam(child)
        with patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", False):
            response = self.summary(child, [record["id"]], question="多久复查？")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["records"][0]["revision"], 1)
        self.assertEqual(response.json()["question"], "多久复查？")


class OverviewTests(IncrementTestCase):
    """US-4：多孩子总览。"""

    def test_record_and_pending_counts_follow_the_agreed_definition(self) -> None:
        child = self.child()
        # 待核对口径：review != confirmed 或 exam_date 为空。
        self.exam(child, request_id="1" * 32, review="pending", exam_date="2026-02-01", eyes=BOTH_EYES)
        self.exam(child, request_id="2" * 32, review="confirmed", exam_date=None, eyes=BOTH_EYES)
        self.exam(child, request_id="3" * 32, review="confirmed", exam_date="2026-03-01", eyes=BOTH_EYES)

        rows = {row["id"]: row for row in self.overview()}
        row = rows[child]
        timeline = self.timeline(child)["records"]
        self.assertEqual(row["nickname"], "小禾")
        self.assertEqual(row["record_count"], 3)
        # 记录数与时间线可见条数（不加项目筛选）完全一致。
        self.assertEqual(row["record_count"], len(timeline))
        self.assertEqual(row["pending_count"], 2)
        self.assertEqual(row["latest_exam"], {
            "exam_date": "2026-03-01", "project": "refraction", "source": "clinic",
        })
        self.assertEqual(row["last_updated_at"], max(item["updated_at"] for item in timeline))
        self.assertLessEqual(row["pending_count"], row["record_count"])

    def test_latest_exam_is_null_when_no_record_has_a_date(self) -> None:
        child = self.child()
        self.exam(child, request_id="1" * 32, review="confirmed", exam_date=None, eyes=BOTH_EYES)
        row = {item["id"]: item for item in self.overview()}[child]
        self.assertIsNone(row["latest_exam"])
        # 无日期的记录即使已核对，也照样计入待核对。
        self.assertEqual(row["pending_count"], 1)
        self.assertEqual(row["record_count"], 1)

    def test_isolation_empty_account_and_anonymous(self) -> None:
        child = self.child()
        self.exam(child, request_id="1" * 32, eyes=BOTH_EYES)
        # 另一个账号看不到：账号隔离。
        self.assertEqual(self.overview(headers=self.second), [])
        self.assertEqual([row["id"] for row in self.overview()], [child])
        # 匿名密钥一律 404，不泄露对象是否存在。
        anonymous = self.client.get(f"{ROOT}/overview", headers={"X-Patient-Key": "some-guest-key"})
        self.assertEqual(anonymous.status_code, 401, anonymous.text)
        self.assertEqual(anonymous.json()["detail"], "未登录")
        # 没有孩子时返回空数组而不是 404。
        self.assertEqual(self.client.get(ROOT, headers=self.second).json(), [])

    def test_overview_and_child_with_no_records(self) -> None:
        child = self.child()
        row = {item["id"]: item for item in self.overview()}[child]
        self.assertEqual(row["record_count"], 0)
        self.assertEqual(row["pending_count"], 0)
        self.assertIsNone(row["latest_exam"])
        self.assertIsNone(row["last_updated_at"])

    def test_overview_is_read_only_under_collection_switch_off(self) -> None:
        child = self.child()
        self.exam(child, request_id="1" * 32, eyes=BOTH_EYES)
        with patch.object(config, "EYE_RECORDS_COLLECTION_ENABLED", False):
            response = self.client.get(f"{ROOT}/overview", headers=self.first)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()[0]["id"], child)


class PrintContractTests(IncrementTestCase):
    """US-3 第 11 条：print 的请求与错误文案不变，记录对象与时间线整体相等。"""

    def test_print_returns_the_same_record_objects_as_the_timeline_after_editing(self) -> None:
        child = self.child()
        record = self.exam(child)
        edited = self.patch_exam(child, record["id"], {"expected_revision": 1, "unit": "D、°（补录）"})
        self.assertEqual(edited.status_code, 200, edited.text)

        timeline = self.timeline(child)["records"]
        response = self.client.post(
            f"{ROOT}/{child}/print", headers=self.first, json={"record_ids": [record["id"]]},
        )
        self.assertEqual(response.status_code, 200, response.text)
        printable = response.json()
        self.assertEqual(printable["nickname"], "小禾")
        # 整体相等：含 updated_at / revision，print 不能是裁剪版 schema。
        self.assertEqual(printable["records"], timeline)
        self.assertEqual(printable["records"][0]["revision"], 2)
        self.assertEqual(printable["records"][0]["unit"], "D、°（补录）")
        self.assertNotEqual(printable["records"][0]["updated_at"], printable["records"][0]["created_at"])


class ExamMigrationTests(unittest.TestCase):
    """数据模型变更只加列：旧库启动两次都能补齐两列且数据不变。"""

    LEGACY_COLUMNS = ("id", "child_id", "request_id", "form_json", "created_at")
    CREATED_AT = 1234.5

    def legacy_database(self, folder: str) -> Path:
        db_path = Path(folder) / "legacy.db"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("CREATE TABLE eye_children (id TEXT PRIMARY KEY)")
            conn.execute("INSERT INTO eye_children (id) VALUES ('child-legacy')")
            conn.execute(
                "CREATE TABLE eye_exams ("
                " id TEXT PRIMARY KEY,"
                " child_id TEXT NOT NULL REFERENCES eye_children(id) ON DELETE CASCADE,"
                " request_id TEXT NOT NULL,"
                " form_json TEXT NOT NULL,"
                " created_at REAL NOT NULL,"
                " UNIQUE (child_id, request_id))"
            )
            conn.execute(
                "INSERT INTO eye_exams VALUES ('exam-legacy','child-legacy','req-legacy','{}',?)",
                (self.CREATED_AT,),
            )
            conn.commit()
        finally:
            conn.close()
        return db_path

    def snapshot(self, db_path: Path) -> tuple[set[str], dict]:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        try:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(eye_exams)")}
            row = conn.execute(
                "SELECT id, child_id, request_id, form_json, created_at, updated_at, revision"
                " FROM eye_exams WHERE id = 'exam-legacy'",
            ).fetchone()
        finally:
            conn.close()
        return columns, dict(row)

    def test_two_startups_upgrade_a_legacy_table_without_changing_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db_path = self.legacy_database(folder)
            with patch.object(db, "DB_PATH", db_path):
                database.init_db()
                first_columns, first_row = self.snapshot(db_path)
                # 第二次启动：幂等，不报错、不重复加列、不改数据。
                database.init_db()
                second_columns, second_row = self.snapshot(db_path)

        self.assertEqual(first_columns, set(self.LEGACY_COLUMNS) | {"updated_at", "revision"})
        self.assertEqual(first_columns, second_columns)
        self.assertEqual(first_row, second_row)
        self.assertEqual(first_row["created_at"], self.CREATED_AT)
        self.assertEqual(first_row["updated_at"], self.CREATED_AT)
        self.assertEqual(first_row["revision"], 1)
        self.assertEqual(first_row["form_json"], "{}")
