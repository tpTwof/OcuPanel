"""Offline regression cases for the second-layer research workflow."""

import io
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image

from test_chat_routes import ApiTestCase
from core import db
from core.exceptions import ApplicationError
from modules.chat.image_review import CLASSIFY_IMAGE
from modules.chat.tools import TurnTools
from modules.files import repository, service as files
from modules.fundus_research import amd, glaucoma, jobs, pathologic_myopia, retinitis_pigmentosa
from modules.fundus_research import repository as job_repository
from modules.fundus_research.chat import wait_for_research
from modules.fundus_research.evaluation import Sample, calibrate, evaluate, validate_manifest
from modules.fundus_research.flair import MODEL_REVISION, PREPROCESS_VERSION
from modules.fundus_research.linear_probe import PROBE_THRESHOLD, PROBE_VERSION
from modules.fundus_research.patient_result import VIEW_CHECK_VERSION, load_patient_release, trial_reply
from modules.fundus_research.service import TASK, TASK_VERSION, ResearchResult, UnreadablePhoto, check_attachment, score_photos
from modules.fundus_research.worker import infer_with_deadline


FUNDUS_SKILLS = ("fundus", "fundus_vascular", "fundus_optic_disc", "fundus_macular", "fundus_myopia", "fundus_peripheral")


class AttachmentResearchTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.headers = self.login_headers()
        self.session = self._new_session(self.headers)
        self.owner = repository.get_session(self.session)["user_id"]
        body = io.BytesIO()
        Image.new("RGB", (20, 12)).save(body, format="PNG")
        self.original = body.getvalue()

    def _new_session(self, headers):
        return self.client.post("/api/patient/sessions", headers=headers,
                                json={}).json()["session"]["session_id"]

    def _upload(self, session=None):
        response = self.client.post(
            f"/api/patient/sessions/{session or self.session}/attachments",
            headers=self.headers, files={"files": ("fundus.png", self.original)},
        )
        self.assertEqual(response.status_code, 201)
        return response.json()["attachments"][-1]["attachment_id"]

    def _inspect(self, attachment_id, quality):
        from modules.chat.image_review import ASSESS_QUALITY

        client = Mock()
        client.vision.side_effect = lambda prompt, _: (
            "fundus" if prompt == CLASSIFY_IMAGE else
            f'{{"quality":"{quality}","issues":[]}}' if prompt == ASSESS_QUALITY else "adequate"
        )
        return TurnTools(self.owner, self.session, client).inspect_image(attachment_id)

    def test_clear_and_usable_pass_the_same_unmodified_original(self):
        for quality, score, signal in (
            ("good", 0.42, "trial_review_suggested"), ("usable", 0.18, "trial_inconclusive"),
        ):
            with self.subTest(quality=quality):
                attachment = self._upload()
                self._inspect(attachment, quality)
                scorer = Mock(return_value=[score])
                result = check_attachment(self.owner, self.session, attachment, scorer, threshold=.30)
                self.assertEqual((result.status, result.score, result.signal), ("completed", score, signal))
                scorer.assert_called_once_with([self.original])

    def test_missing_rejected_conflicting_and_foreign_reviews_never_score(self):
        approved = self._upload()
        self._inspect(approved, "good")
        other_session = self._new_session(self.headers)
        different_account = self._new_session(self.login_headers("other-fundus-user"))
        other_user = repository.get_session(different_account)["user_id"]
        scorer = Mock()
        for owner, session in ((self.owner, other_session), (other_user, self.session)):
            with self.assertRaises(ApplicationError) as caught:
                check_attachment(owner, session, approved, scorer)
            self.assertEqual(caught.exception.status_code, 404)

        replaced = self._upload()
        self.assertEqual(check_attachment(self.owner, self.session, replaced, scorer).status, "not_eligible")
        for image_type, quality, eligible in (
            ("fundus", "reject", False), ("fundus", "reject", True),
            ("fundus", "uncertain", None), ("uncertain", None, None), ("other", None, False),
        ):
            attachment = self._upload()
            files.record_fundus_review(self.owner, self.session, attachment, self.original,
                                        image_type, quality, eligible, 1)
            self.assertEqual(check_attachment(self.owner, self.session, attachment, scorer).status,
                             "not_eligible")
        tissue_missing = check_attachment(self.owner, self.session, approved, scorer,
                                          missing_required_field=True)
        self.assertEqual((tissue_missing.status, tissue_missing.score), ("ungradable", None))
        scorer.assert_not_called()

    def test_late_review_cannot_reopen_a_more_recent_denial_and_delete_cascades(self):
        attachment = self._upload()
        for quality, time in (("reject", 2), ("good", 1)):
            files.record_fundus_review(self.owner, self.session, attachment, self.original,
                                        "fundus", quality, quality == "good", time)
        self.assertIsNone(files.fundus_research_photo(self.owner, self.session, attachment))
        self.client.delete(f"/api/files/attachments/{attachment}", headers=self.headers)
        self.assertIsNone(repository.get_fundus_review(attachment))

    def test_enabled_chat_research_queues_without_scoring_on_chat_thread(self):
        attachment = self._upload()
        ref = (self.owner, self.session, attachment)
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"):
            quality = self._inspect(attachment, "usable")
            self.assertEqual(quality["quality"], "usable")
            self.assertNotIn("score", quality)
            queued = jobs.status(*ref)
            self.assertEqual(queued["status"], "queued")
            infer = Mock(return_value=ResearchResult(attachment, "completed", score=.42))
            self.assertTrue(jobs.run_next(infer, 60))
            infer.assert_called_once_with(attachment, self.original)
            result = jobs.status(*ref)
            self.assertEqual((result["id"], result["status"], result["score"]), (queued["id"], "completed", .42))
            self.assertEqual(result["model_revision"], MODEL_REVISION)
            self.assertEqual(result["preprocess_version"], PREPROCESS_VERSION)
            self._inspect(attachment, "reject")
            self.assertFalse(jobs.run_next(infer, 60))
            self.assertEqual(jobs.status(*ref)["status"], "not_eligible")

    def test_chat_streams_verified_progress_then_score_when_threshold_pending(self):
        attachment = self._upload()
        client = Mock()
        captured = {}
        client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', "adequate"]

        def process(*args, **kwargs):
            jobs.run_next(lambda *_: ResearchResult(attachment, "completed", score=.42), 60)
            return wait_for_research(*args, **kwargs)

        def reply(messages, *, on_text, **_kwargs):
            captured.update(json.loads(messages[-1]["content"]))
            self.assertIsNone(on_text)
            return captured["skill_results"][0]["approved_reply"]

        client.stream_reply.side_effect = reply
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "modules.chat.service.platform_client", return_value=client,
        ), patch(
            "modules.chat.service.wait_for_research", side_effect=process,
        ):
            response = self.client.post(f"/api/patient/sessions/{self.session}/messages", headers=self.headers,
                                        json={"skill": "fundus", "attachment_ids": [attachment],
                                              "client_message_id": "fundus-progress"})

        self.assertEqual(response.status_code, 200)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual([event["type"] for event in events], [
            "start", "progress_delta", "progress_delta", "progress_delta", "delta", "done",
        ])
        progress = "".join(event["text"] for event in events if event["type"] == "progress_delta")
        self.assertEqual(progress,
                         "已收到照片，正在确认它是否为单眼彩色眼底原图。"
                         "已确认是单眼彩色眼底照，正在检查画质和眼底可见范围。"
                         "照片已通过一般画质检查，正在确认本次检查所需区域是否可见。")
        expected = trial_reply("糖网相关影像信号", .42, None, task_version=TASK_VERSION)
        self.assertEqual(captured["skill_results"], [{"research_status": "threshold_pending", "approved_reply": expected}])
        saved = events[-1]["data"]["assistant_message"]
        self.assertEqual(saved["text"], events[-2]["text"])
        self.assertEqual(saved["meta"]["fundus_result"]["score"], .42)
        self.assertIsNone(saved["meta"]["fundus_result"]["threshold"])
        self.assertEqual(saved["meta"]["analysis_progress"], progress)
        self.assertNotIn("正在确认", saved["text"])

        session_url = f"/api/patient/sessions/{self.session}"
        history = self.client.get(session_url, headers=self.headers)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json()["messages"][-1], saved)
        self.assertEqual(history.json()["transcript"][-1]["meta"]["analysis_progress"], progress)

        exported = self.client.get(f"{session_url}/export", headers=self.headers)
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(exported.json()["session"]["messages"][-1], saved)

    def _released_chat_client(self, release_path: Path, *, task_version=TASK_VERSION, threshold=.42):
        release = {
            "release_id": "fixture-release",
            "validation_reference": "synthetic integration fixture",
            "task": TASK,
            "task_version": task_version,
            "model_revision": MODEL_REVISION,
            "preprocess_version": PREPROCESS_VERSION,
            "view_check_version": VIEW_CHECK_VERSION,
            "vision_model": "fixture-vision",
            "required_views": ["macula", "optic_disc"],
            "threshold": threshold,
        }
        release_path.write_text(json.dumps(release), encoding="utf-8")
        client = Mock(model=release["vision_model"])
        self.stack.enter_context(patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"))
        self.stack.enter_context(patch("core.config.PLATFORM_LLM_MODEL", release["vision_model"]))
        self.stack.enter_context(patch("core.config.FUNDUS_PATIENT_RELEASE", str(release_path)))
        self.stack.enter_context(patch("modules.chat.service.platform_client", return_value=client))
        return client

    def _fundus_events(self, attachment: str, turn_id: str, *, skill: str = "fundus") -> list[dict]:
        response = self.client.post(
            f"/api/patient/sessions/{self.session}/messages", headers=self.headers,
            json={"skill": skill, "attachment_ids": [attachment], "client_message_id": turn_id},
        )
        self.assertEqual(response.status_code, 200)
        return [json.loads(line) for line in response.text.splitlines()]

    def test_report_image_keeps_its_detected_type_in_the_reply(self):
        client = Mock()
        client.vision.return_value = "text"

        def reply(messages, *, on_text, **_kwargs):
            facts, = json.loads(messages[-1]["content"])["skill_results"]
            text = facts.get("approved_reply", "请上传一张单眼彩色眼底照。")
            if on_text:
                on_text(text)
            return text

        client.stream_reply.side_effect = reply
        with patch("modules.chat.service.platform_client", return_value=client):
            for skill in FUNDUS_SKILLS:
                with self.subTest(skill=skill):
                    client.vision.reset_mock()
                    attachment = self._upload()
                    events = self._fundus_events(attachment, f"report-{skill}", skill=skill)
                    self.assertEqual(events[-1]["type"], "done")
                    message = events[-1]["data"]["assistant_message"]
                    self.assertIn("检查单或报告截图", message["text"])
                    self.assertIn("请上传一张单眼彩色眼底原图", message["text"])
                    self.assertEqual("".join(event["text"] for event in events if event["type"] == "delta"),
                                     message["text"])
                    self.assertEqual(client.vision.call_count, 1)

    def test_fundus_inputs_are_rejected_before_model_calls(self):
        first, second = self._upload(), self._upload()
        other_headers = self.login_headers("other-fundus-account")
        other_session = self._new_session(other_headers)
        same_account_session = self._new_session(self.headers)
        document = self.client.post(
            f"/api/patient/sessions/{self.session}/attachments", headers=self.headers,
            files={"files": ("report.txt", b"Synthetic report")},
        )
        self.assertEqual(document.status_code, 201)
        report = document.json()["attachments"][-1]["attachment_id"]
        cases = (
            ("anonymous", self.session, {}, [first], 401),
            ("other_account", other_session, other_headers, [first], 404),
            ("other_session", same_account_session, self.headers, [first], 404),
            ("missing", self.session, self.headers, [], 422),
            ("two_images", self.session, self.headers, [first, second], 422),
            ("document", self.session, self.headers, [report], 422),
        )
        with patch("modules.chat.service.platform_client") as model:
            for skill in FUNDUS_SKILLS:
                for name, session, headers, attachments, status in cases:
                    with self.subTest(skill=skill, case=name):
                        response = self.client.post(f"/api/patient/sessions/{session}/messages", headers=headers, json={
                            "skill": skill, "attachment_ids": attachments, "client_message_id": name,
                        })
                        self.assertEqual(response.status_code, status, response.text)
            model.assert_not_called()

    def test_queue_progress_only_reports_verified_facts(self):
        attachment = self._upload()
        client = Mock()
        client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', "adequate"]

        def reply(messages, *, on_text, **_kwargs):
            result, = json.loads(messages[-1]["content"])["skill_results"]
            text = result.get("approved_reply", "本次眼底分析未完成，请重新上传图片再试一次。")
            if on_text:
                on_text(text)
            return text

        client.stream_reply.side_effect = reply
        clock = count(start=0, step=25)
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "modules.chat.service.platform_client", return_value=client,
        ), patch("modules.chat.service.monotonic", side_effect=lambda: next(clock)), patch(
            "modules.fundus_research.chat.monotonic", side_effect=lambda: next(clock),
        ):
            events = self._fundus_events(attachment, "queue-progress")

        progress = [event["text"] for event in events if event["type"] == "progress_delta"]
        self.assertIn("照片可用于后续检查，糖网相关影像信号检查正在等待开始。", progress)
        self.assertNotIn("已留存", "".join(progress))
        self.assertEqual(events[-1]["type"], "done")
        message = events[-1]["data"]["assistant_message"]["text"]
        self.assertIn("可以重试", message)
        self.assertNotIn("重新上传", message)
        self.assertNotIn("等待开始", message)

    def test_specialized_skills_queue_only_selected_task_and_require_its_views(self):
        client = Mock(model="fixture-vision")
        client.stream_reply.side_effect = lambda messages, **kwargs: (
            json.loads(messages[-1]["content"])["skill_results"][0]["approved_reply"]
        )
        cases = (
            ("fundus_vascular", TASK, PROBE_VERSION, "黄斑、视盘"),
            ("fundus_optic_disc", glaucoma.TASK, glaucoma.VERSION, "视盘"),
            ("fundus_macular", amd.TASK, amd.VERSION, "黄斑"),
            ("fundus_myopia", pathologic_myopia.TASK, pathologic_myopia.VERSION, "黄斑、视盘"),
            ("fundus_peripheral", retinitis_pigmentosa.TASK, retinitis_pigmentosa.VERSION, "周边视网膜"),
        )

        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "core.config.FUNDUS_RESEARCH_LINEAR_PROBE", True,
        ), patch("modules.chat.service.platform_client", return_value=client):
            for skill, task, version, views in cases:
                for view_status in ("adequate", "missing", "uncertain", "unexpected_output"):
                    with self.subTest(skill=skill, view=view_status):
                        attachment = self._upload()
                        ref = (self.owner, self.session, attachment)
                        client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', view_status]

                        def process(*args, **kwargs):
                            self.assertEqual(jobs.status(*ref, task=task)["status"], "queued")
                            self.assertTrue(jobs.run_next(lambda *_: ResearchResult(
                                attachment, "completed", score=.33, task=task, task_version=version,
                            ), 60, task_version=version))
                            return wait_for_research(*args, **kwargs)

                        with patch("modules.chat.service.wait_for_research", side_effect=process):
                            events = self._fundus_events(attachment, f"{skill}-{view_status}", skill=skill)
                        self.assertEqual(events[-1]["type"], "done")
                        self.assertIn(f"清楚看见：{views}。", client.vision.call_args.args[0])
                        if skill == "fundus_peripheral":
                            self.assertIn("普通中央眼底照输出 missing", client.vision.call_args.args[0])
                        message = events[-1]["data"]["assistant_message"]["text"]
                        if view_status == "adequate":
                            self.assertIn("原始影像评分：`0.33`", message)
                            self.assertEqual(jobs.status(*ref, task=task)["status"], "completed")
                        else:
                            expected = (f"照片未清楚显示{views}" if view_status == "missing"
                                        else f"无法确认{views}是否清晰可见")
                            self.assertIn(expected, message)
                            self.assertEqual(jobs.status(*ref, task=task)["status"], "not_submitted")
                        for _, other_task, _, _ in cases:
                            if other_task != task:
                                self.assertEqual(jobs.status(*ref, task=other_task)["status"], "not_submitted")

    def test_released_scores_reach_patient_chat_at_both_sides_of_threshold(self):
        folder = self.stack.enter_context(TemporaryDirectory())
        client = self._released_chat_client(Path(folder) / "release.json")

        def reply(messages, *, on_text, **_kwargs):
            self.assertIsNone(on_text)
            result, = json.loads(messages[-1]["content"])["skill_results"]
            self.assertEqual(set(result), {"research_status", "approved_reply"})
            return result["approved_reply"]

        client.stream_reply.side_effect = reply
        for score, signal in ((.42, "signal_detected"), (.39, "signal_not_detected")):
            with self.subTest(signal=signal):
                attachment = self._upload()
                client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', "adequate"]

                def process(*args, **kwargs):
                    jobs.run_next(lambda *_: ResearchResult(attachment, "completed", score=score), 60)
                    return wait_for_research(*args, **kwargs)

                with patch("modules.chat.service.wait_for_research", side_effect=process):
                    events = self._fundus_events(attachment, signal)
                    vision_calls = client.vision.call_count
                    replay = self._fundus_events(attachment, signal)
                    self.assertEqual(replay, [event for event in events if event["type"] != "progress_delta"])
                    self.assertEqual(client.vision.call_count, vision_calls)

                expected = trial_reply("糖网相关影像信号", score, .42, task_version=TASK_VERSION)
                self.assertEqual(events[-2], {"type": "delta", "text": expected})
                message = events[-1]["data"]["assistant_message"]
                self.assertEqual(message["text"], expected)
                self.assertEqual(message["meta"]["fundus_result"]["signal"], signal)
                self.assertEqual(message["meta"]["fundus_result"]["release_id"], "fixture-release")
                self.assertEqual(message["meta"]["fundus_result"]["score"], score)

    def test_missing_views_prevent_model_scoring_for_patient_result(self):
        folder = self.stack.enter_context(TemporaryDirectory())
        client = self._released_chat_client(Path(folder) / "release.json")
        attachment = self._upload()
        client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', "missing"]

        def reply(messages, *, on_text, **_kwargs):
            result, = json.loads(messages[-1]["content"])["skill_results"]
            self.assertEqual(result["research_status"], "ungradable")
            text = result["research_reason"]
            on_text(text)
            return text

        client.stream_reply.side_effect = reply
        events = self._fundus_events(attachment, "missing-view")
        self.assertEqual(events[-2]["text"], "照片未清楚显示黄斑、视盘")
        self.assertEqual(jobs.status(self.owner, self.session, attachment)["status"], "not_submitted")

    def test_linear_probe_uses_its_own_queue_and_default_threshold_without_matching_profile(self):
        folder = self.stack.enter_context(TemporaryDirectory())
        client = self._released_chat_client(Path(folder) / "release.json")
        legacy_attachment = self._upload()
        self._inspect(legacy_attachment, "good")
        legacy_ref = (self.owner, self.session, legacy_attachment)
        legacy_job = jobs.status(*legacy_ref)
        self.assertEqual(legacy_job["task_version"], TASK_VERSION)

        def reply(messages, *, on_text, **_kwargs):
            result, = json.loads(messages[-1]["content"])["skill_results"]
            self.assertIsNone(on_text)
            return result["approved_reply"]

        client.stream_reply.side_effect = reply
        with patch("core.config.FUNDUS_RESEARCH_LINEAR_PROBE", True):
            for score, signal in ((PROBE_THRESHOLD, "trial_review_suggested"), (0.0, "trial_inconclusive")):
                with self.subTest(signal=signal):
                    attachment = self._upload()
                    client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', "adequate"]
                    ref = (self.owner, self.session, attachment)

                    def process(*args, **kwargs):
                        infer = Mock(return_value=ResearchResult(
                            attachment, "completed", score=score, task_version=PROBE_VERSION,
                        ))
                        self.assertTrue(jobs.run_next(infer, 60))
                        infer.assert_called_once_with(attachment, self.original)
                        return wait_for_research(*args, **kwargs)

                    with patch("modules.chat.service.wait_for_research", side_effect=process):
                        events = self._fundus_events(attachment, signal)
                    self.assertEqual(events[-1]["type"], "done")
                    message = events[-1]["data"]["assistant_message"]
                    expected = trial_reply("糖网相关影像信号", score, PROBE_THRESHOLD, task_version=PROBE_VERSION)
                    self.assertEqual(message["text"], expected)
                    self.assertIn("加权求和并加上截距", message["text"])
                    shown = message["meta"]["fundus_result"]
                    self.assertNotIn("release_id", shown)
                    result = jobs.status(*ref)
                    self.assertEqual((shown["score"], shown["threshold"]), (result["score"], result["threshold"]))
                    self.assertEqual(result["task_version"], PROBE_VERSION)
                    self.assertEqual(result["threshold"], PROBE_THRESHOLD)
                    self.assertEqual(result["signal"], signal)
        self.assertEqual(jobs.status(*legacy_ref)["status"], "queued")

    def test_explicit_linear_probe_trial_reaches_patient_chat(self):
        path = Path(self.stack.enter_context(TemporaryDirectory())) / "release.json"
        client = self._released_chat_client(path, task_version=PROBE_VERSION, threshold=PROBE_THRESHOLD)

        def reply(messages, *, on_text, **_kwargs):
            result, = json.loads(messages[-1]["content"])["skill_results"]
            self.assertIsNone(on_text)
            self.assertEqual(set(result), {"research_status", "approved_reply"})
            return result["approved_reply"]

        client.stream_reply.side_effect = reply
        with patch("core.config.FUNDUS_RESEARCH_LINEAR_PROBE", True):
            for score, signal in ((PROBE_THRESHOLD, "trial_review_suggested"), (0.0, "trial_inconclusive")):
                with self.subTest(signal=signal):
                    attachment = self._upload()
                    client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', "adequate"]

                    def process(*args, **kwargs):
                        self.assertTrue(jobs.run_next(lambda *_: ResearchResult(
                            attachment, "completed", score=score, task_version=PROBE_VERSION,
                        ), 60))
                        return wait_for_research(*args, **kwargs)

                    with patch("modules.chat.service.wait_for_research", side_effect=process):
                        events = self._fundus_events(attachment, signal)
                    expected = trial_reply("糖网相关影像信号", score, PROBE_THRESHOLD, task_version=PROBE_VERSION)
                    self.assertEqual(events[-2]["text"], expected)
                    result = events[-1]["data"]["assistant_message"]["meta"]["fundus_result"]
                    self.assertEqual(result["signal"], signal)
                    self.assertEqual(result["score"], score)

            profile = json.loads(path.read_text(encoding="utf-8"))
            for overrides in ({"threshold": 0.0}, {"required_views": ["macula"]}):
                path.write_text(json.dumps({**profile, **overrides}), encoding="utf-8")
                self.assertIsNone(load_patient_release())

    def test_fundus_chat_returns_per_task_scores_and_keeps_available_results(self):
        folder = Path(self.stack.enter_context(TemporaryDirectory()))
        dr_path = folder / "dr.json"
        client = self._released_chat_client(dr_path, task_version=PROBE_VERSION, threshold=PROBE_THRESHOLD)
        glaucoma_path = folder / "glaucoma.json"
        profile = json.loads(dr_path.read_text(encoding="utf-8"))
        glaucoma_path.write_text(json.dumps({
            **profile, "release_id": "glaucoma-fixture", "task": glaucoma.TASK, "task_version": glaucoma.VERSION,
            "required_views": ["optic_disc"], "threshold": 0.3,
        }), encoding="utf-8")

        def reply(messages, *, on_text, **_kwargs):
            self.assertIsNone(on_text)
            result, = json.loads(messages[-1]["content"])["skill_results"]
            return result["approved_reply"]

        client.stream_reply.side_effect = reply
        with patch("core.config.FUNDUS_RESEARCH_LINEAR_PROBE", True), patch(
            "core.config.FUNDUS_RESEARCH_GLAUCOMA", True,
        ), patch("core.config.FUNDUS_GLAUCOMA_PATIENT_RELEASE", str(glaucoma_path)):
            for scenario, regions in (("both", ["adequate"]), ("disc_only", ["missing", "adequate"]),
                                      ("neither", ["missing", "missing"]), ("glaucoma_failed", ["adequate"]),
                                      ("unreleased", ["adequate"])):
                with self.subTest(scenario=scenario):
                    attachment = self._upload()
                    client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', *regions]
                    ref = self.owner, self.session, attachment

                    def process(*args, **kwargs):
                        for task, version, score in ((TASK, PROBE_VERSION, 0.42), (glaucoma.TASK, glaucoma.VERSION, 0.1)):
                            if jobs.status(*ref, task=task)["status"] == "queued":
                                if scenario == "glaucoma_failed" and task == glaucoma.TASK:
                                    prediction = ResearchResult(attachment, "failed", "inference_failed",
                                                                task=task, task_version=version)
                                else:
                                    prediction = ResearchResult(attachment, "completed", score=score,
                                                                task=task, task_version=version)
                                self.assertTrue(jobs.run_next(lambda *_: prediction, 60, task_version=version))
                        return wait_for_research(*args, **kwargs)

                    with patch("modules.chat.service.wait_for_research", side_effect=process), patch(
                        "core.config.FUNDUS_GLAUCOMA_PATIENT_RELEASE",
                        "" if scenario == "unreleased" else str(glaucoma_path),
                    ):
                        events = self._fundus_events(attachment, f"multi-{scenario}")
                    self.assertEqual(events[-1]["type"], "done")
                    message = events[-1]["data"]["assistant_message"]
                    if scenario == "both":
                        self.assertIn("原始影像评分：`0.42`", message["text"])
                        self.assertIn("原始影像评分：`0.1`", message["text"])
                        self.assertIn("复核阈值 `0.3`", message["text"])
                        self.assertIn("未达到复核阈值", message["text"])
                        self.assertEqual([row["task"] for row in message["meta"]["fundus_results"]],
                                         [TASK, glaucoma.TASK])
                    elif scenario == "disc_only":
                        self.assertIn("照片未清楚显示黄斑、视盘", message["text"])
                        self.assertIn("原始影像评分：`0.1`", message["text"])
                        self.assertEqual(jobs.status(*ref)["status"], "not_submitted")
                    elif scenario == "glaucoma_failed":
                        self.assertIn("原始影像评分：`0.42`", message["text"])
                        self.assertIn("青光眼相关视盘影像信号。本次未能完成评分", message["text"])
                        self.assertEqual(jobs.status(*ref, task=glaucoma.TASK)["status"], "failed")
                        self.assertNotIn("fundus_results", message["meta"])
                    elif scenario == "unreleased":
                        self.assertIn("**AI 试用结果 · 青光眼相关视盘影像信号**", message["text"])
                        self.assertIn("原始影像评分：`0.1`\n- 复核状态：复核阈值待定", message["text"])
                        self.assertEqual(message["text"].count("影像评分"), 2)
                        shown = message["meta"]["fundus_results"][-1]
                        with patch("core.config.FUNDUS_GLAUCOMA_PATIENT_RELEASE", ""):
                            result = jobs.status(*ref, task=glaucoma.TASK)
                        self.assertEqual(result["status"], "completed")
                        self.assertEqual(shown["signal"], result["signal"])
                        self.assertEqual((shown["score"], shown["threshold"]), (result["score"], result["threshold"]))
                    else:
                        self.assertIn("照片未清楚显示视盘", message["text"])
                        self.assertEqual(jobs.status(*ref, task=glaucoma.TASK)["status"], "not_submitted")

    def test_changed_release_or_rewritten_result_is_never_emitted(self):
        folder = self.stack.enter_context(TemporaryDirectory())
        path = Path(folder) / "release.json"
        client = self._released_chat_client(path)

        for scenario in ("rewritten", "withdrawn"):
            with self.subTest(scenario=scenario):
                attachment = self._upload()
                client.vision.side_effect = ["fundus", '{"quality":"usable","issues":[]}', "adequate"]

                def process(*args, **kwargs):
                    jobs.run_next(lambda *_: ResearchResult(attachment, "completed", score=.50), 60)
                    return wait_for_research(*args, **kwargs)

                def reply(messages, *, on_text, **_kwargs):
                    self.assertIsNone(on_text)
                    if scenario == "rewritten":
                        return trial_reply("糖网相关影像信号", .30, .42, task_version=TASK_VERSION)
                    path.write_text("{}", encoding="utf-8")
                    return trial_reply("糖网相关影像信号", .50, .42, task_version=TASK_VERSION)

                client.stream_reply.side_effect = reply
                with patch("modules.chat.service.wait_for_research", side_effect=process):
                    events = self._fundus_events(attachment, scenario)
                    self.assertEqual([event["type"] for event in events if event["type"] != "progress_delta"],
                                     ["start", "error"])

    def test_job_deduplication_lease_recovery_timeout_and_retry(self):
        attachment = self._upload()
        ref = (self.owner, self.session, attachment)
        self._inspect(attachment, "good")
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(lambda _: jobs.submit(*ref), range(2))
        self.assertEqual(first["id"], second["id"])
        now = db.now()
        version = (TASK_VERSION, MODEL_REVISION, PREPROCESS_VERSION)
        interrupted = job_repository.claim(now, now + 10, *version)
        self.assertIsNone(job_repository.claim(now + 1, now + 11, *version))
        with patch.object(db, "now", return_value=now + 11):
            infer = Mock(return_value=ResearchResult(attachment, "failed", "inference_timeout"))
            self.assertTrue(jobs.run_next(infer, 60))
        job_repository.finish(first["id"], interrupted["attempt"], "completed", None, .99, now + 12)
        failed = jobs.status(*ref)
        self.assertEqual((failed["status"], failed["reason"], failed["attempt"], failed["score"]),
                         ("failed", "inference_timeout", 2, None))
        self.assertEqual(jobs.submit(*ref)["status"], "failed")
        self.assertEqual(jobs.submit(*ref, retry=True)["id"], first["id"])
        self.assertEqual(jobs.status(*ref)["status"], "queued")

    def test_invalidated_attempts_cannot_save_results(self):
        for action in ("new_review", "delete", "expire", "delete_session"):
            with self.subTest(action=action):
                attachment = self._upload()
                ref = (self.owner, self.session, attachment)
                self._inspect(attachment, "good")
                jobs.submit(*ref)

                def infer(attachment_id, _):
                    if action == "new_review":
                        self._inspect(attachment_id, "reject")
                    elif action == "delete":
                        self.client.delete(f"/api/files/attachments/{attachment_id}", headers=self.headers)
                    else:
                        with db.connect() as conn:
                            if action == "expire":
                                conn.execute("UPDATE file_attachments SET retention_until = '2000-01-01' "
                                             "WHERE attachment_id = ?", (attachment_id,))
                            else:
                                conn.execute("DELETE FROM care_sessions WHERE id = ?", (self.session,))
                    return ResearchResult(attachment_id, "completed", score=.42)

                self.assertTrue(jobs.run_next(infer, 60))
                with db.connect() as conn:
                    saved = conn.execute("SELECT 1 FROM fundus_research_jobs WHERE attachment_id = ?",
                                         (attachment,)).fetchone()
                self.assertIsNone(saved)

    def test_job_status_and_submit_enforce_ownership_and_required_field(self):
        attachment = self._upload()
        self._inspect(attachment, "good")
        other_session = self._new_session(self.headers)
        other_user = repository.get_session(
            self._new_session(self.login_headers("different-research-user")),
        )["user_id"]
        for operation in (jobs.status, jobs.submit):
            for user, session in ((self.owner, other_session), (other_user, self.session)):
                with self.assertRaises(ApplicationError) as caught:
                    operation(user, session, attachment)
                self.assertEqual(caught.exception.status_code, 404)
        result = jobs.submit(self.owner, self.session, attachment, missing_required_field=True)
        self.assertEqual((result["status"], result["reason"]), ("ungradable", "required_field_missing"))
        infer = Mock()
        self.assertFalse(jobs.run_next(infer, 60))
        infer.assert_not_called()


class ResearchOutputTests(unittest.TestCase):
    def test_calibration_uses_validation_positives_and_accepts_ties(self):
        grades = [2, 2, 3, 4, 0, 1]
        samples = [Sample(str(i), f"patient-{i}", "validation", f"{i:064x}", grade, "good")
                   for i, grade in enumerate(grades)]
        manifest = validate_manifest(samples + [Sample("holdout", "holdout-patient", "test", "f" * 64, 4, "good")])
        rows = [
            dict(sample_id=sample.sample_id, image_sha256=sample.image_sha256,
                 task=TASK, model_version="fixed", status="completed", score=score)
            for sample, score in zip(samples, [.9, .6, .6, .3, .4, .6], strict=True)
        ]
        result = calibrate(manifest, rows, target_sensitivity=.5)
        self.assertEqual((result["threshold"], result["overall"]["sensitivity"]), (.6, .75))
        self.assertEqual(result["overall"]["specificity"], .5)
        with self.assertRaises(ValueError):
            calibrate(manifest, rows + [{**rows[0], "sample_id": "holdout", "image_sha256": "f" * 64}],
                      target_sensitivity=.5)

    def test_image_only_external_test_omits_unknown_patient_counts_and_intervals(self):
        samples = [Sample(str(i), None, "test", f"{i:064x}", grade, "unknown")
                   for i, grade in enumerate([0, 2])]
        with self.assertRaises(ValueError):
            validate_manifest(samples)
        with self.assertRaises(ValueError):
            validate_manifest([replace(samples[0], split="validation")], image_only=True)
        manifest = validate_manifest(samples, image_only=True)
        rows = [
            dict(sample_id=sample.sample_id, image_sha256=sample.image_sha256,
                 task=TASK, model_version="fixed", status="completed", score=score)
            for sample, score in zip(samples, [-.2, .2], strict=True)
        ]
        report = evaluate(manifest, rows, split="test", threshold=0)["overall"]
        self.assertEqual(report["samples"], 2)
        self.assertIsNone(report["patients"])
        self.assertIsNone(report["sensitivity_ci95"])
        self.assertIsNone(report["specificity_ci95"])

    def test_worker_terminates_inference_when_deadline_expires(self):
        result = infer_with_deadline(Path("unused-assets"), "attachment", b"image", timeout=.001)
        self.assertEqual((result.status, result.reason), ("failed", "inference_timeout"))

    def test_threshold_boundaries_and_non_finite_scores(self):
        samples = [(str(i), bytes([i])) for i in range(5)]
        scores = [.29, .30, .42, float("nan"), float("inf")]
        result = score_photos(samples, Mock(return_value=scores), .30)
        self.assertEqual([row.signal for row in result],
                         ["trial_inconclusive", "trial_review_suggested", "trial_review_suggested", None, None])
        self.assertEqual([row.status for row in result],
                         ["completed", "completed", "completed", "failed", "failed"])
        for error, reason in (
            (TimeoutError(), "inference_timeout"), (FileNotFoundError(), "model_asset_missing"),
            (RuntimeError(), "inference_failed"),
        ):
            row, = score_photos(samples[:1], Mock(side_effect=error), .30)
            self.assertEqual((row.status, row.score, row.signal), ("failed", None, None))
            self.assertEqual(row.reason, reason)

    def test_unreadable_batch_member_does_not_change_other_results(self):
        def score(photos):
            if b"bad" in photos:
                raise UnreadablePhoto()
            return [.42] * len(photos)

        samples = [("good", b"ok"), ("bad", b"bad")]
        batch = score_photos(samples, score, .30)
        self.assertEqual(batch, [score_photos([sample], score, .30)[0] for sample in samples])
        self.assertEqual(batch[1].status, "ungradable")

    def test_paired_evaluation_guard_and_metrics(self):
        rows = [Sample(str(i), f"patient-{i}", "test", f"{i:064x}", grade, "good")
                for i, grade in enumerate([3, 0, 4, 1, 2])]
        manifest = validate_manifest(rows)
        baseline = [
            dict(sample_id=sample.sample_id, image_sha256=sample.image_sha256, task=TASK,
                 model_version="test-model", score=score, status=status)
            for sample, score, status in zip(rows, [.8, .2, .1, None, None],
                                             ["completed", "completed", "completed", "ungradable", "failed"])
        ]
        report = evaluate(manifest, baseline, split="test", threshold=.5)["overall"]
        self.assertEqual((report["tp"], report["tn"], report["fn"]), (1, 1, 1))
        self.assertEqual((report["coverage"], report["ungradable_rate"], report["failure_rate"]), (.6, .2, .2))
        self.assertEqual((report["sensitivity"], report["specificity"], report["auroc"]), (.5, 1, .5))
        with self.assertRaises(ValueError):
            evaluate(manifest, baseline[:-1], split="test", threshold=.5)
        with self.assertRaises(ValueError):
            evaluate(manifest, [{**baseline[0], "image_sha256": rows[1].image_sha256}, *baseline[1:]],
                     split="test", threshold=.5)
        with self.assertRaisesRegex(ValueError, "同一患者"):
            validate_manifest([rows[0], replace(rows[1], patient_id=rows[0].patient_id, split="validation")])
        with self.assertRaisesRegex(ValueError, "近重复"):
            validate_manifest([replace(rows[0], duplicate_group="A"),
                               replace(rows[1], duplicate_group="A", split="validation")])
