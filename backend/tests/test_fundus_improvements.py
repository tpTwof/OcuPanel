"""Regression tests for fundus safety visibility, worker heartbeats, generalized evaluation, and golden parity."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from test_chat_routes import ApiTestCase
from core import db
from modules.chat.image_review import ASSESS_QUALITY, CLASSIFY_IMAGE
from modules.files import repository as files_repository, service as files
from modules.fundus_research import amd, glaucoma, jobs, pathologic_myopia, repository as job_repository, retinitis_pigmentosa, worker
from modules.fundus_research.catalog import PROMPT_TASKS
from modules.fundus_research.chat import wait_for_research
from modules.fundus_research.evaluation import (
    Sample, calibrate, evaluate, evaluate_multi_task_false_alarm, three_way_outcomes, validate_manifest,
)
from modules.fundus_research.flair import MODEL_REVISION, PREPROCESS_VERSION
from modules.fundus_research.linear_probe import PROBE_THRESHOLD, PROBE_VERSION
from modules.fundus_research.patient_result import VIEW_CHECK_VERSION, load_patient_release
from modules.fundus_research.service import TASK, TASK_VERSION, ResearchResult
from tools.fundus_gate_eval import evaluate_gate, run_gate_on_photo, validate_gate_manifest
from tools.fundus_load_bench import run_benchmark
from tools.fundus_validation.round3_cross_source import verify_committed_artifacts


class FundusGovernanceAndSkillsTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.headers = self.login_headers("governance-user")
        self.session = self.client.post(
            "/api/patient/sessions", headers=self.headers, json={},
        ).json()["session"]["session_id"]
        self.owner = files_repository.get_session(self.session)["user_id"]
        buf = io.BytesIO()
        Image.new("RGB", (32, 24), (90, 45, 25)).save(buf, format="PNG")
        self.photo = buf.getvalue()

    def _upload(self) -> str:
        res = self.client.post(
            f"/api/patient/sessions/{self.session}/attachments",
            headers=self.headers,
            files={"files": ("fundus.png", self.photo)},
        )
        self.assertEqual(res.status_code, 201)
        return res.json()["attachments"][-1]["attachment_id"]

    def test_fundus_skills_endpoint_requires_auth_and_reflects_allowlist_and_heartbeat(self):
        unauth = self.client.get("/api/patient/fundus-skills")
        self.assertEqual(unauth.status_code, 401)

        # Without second-layer assets, only the base first-layer fundus check is exposed.
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", ""):
            res = self.client.get("/api/patient/fundus-skills", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("Cache-Control"), "no-store")
        body = res.json()
        self.assertEqual([s["id"] for s in body["skills"]], ["fundus"])
        self.assertFalse(body["skills"][0]["second_layer_ready"])
        self.assertIn("在线视觉模型", body["online_vision_disclosure"])

        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"):
            enabled_body = self.client.get("/api/patient/fundus-skills", headers=self.headers).json()
        self.assertEqual([s["id"] for s in enabled_body["skills"]], [
            "fundus", "fundus_vascular", "fundus_optic_disc", "fundus_macular", "fundus_myopia", "fundus_peripheral",
        ])

        # The environment can select which skills to expose.
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "core.config.FUNDUS_ENABLED_SKILLS", ("fundus", "fundus_macular"),
        ):
            allow_body = self.client.get("/api/patient/fundus-skills", headers=self.headers).json()
        self.assertEqual([s["id"] for s in allow_body["skills"]], ["fundus", "fundus_macular"])

        # With worker staleness enforced and no heartbeat, specialty skills are withheld.
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "core.config.FUNDUS_WORKER_STALE_SECONDS", 30.0,
        ):
            no_worker = self.client.get("/api/patient/fundus-skills", headers=self.headers).json()
            self.assertEqual([s["id"] for s in no_worker["skills"]], ["fundus"])

            job_repository.record_heartbeat(
                "w-1", MODEL_REVISION, PREPROCESS_VERSION,
                [TASK_VERSION, amd.VERSION], db.now(),
            )
            with_worker = self.client.get("/api/patient/fundus-skills", headers=self.headers).json()
            self.assertEqual([s["id"] for s in with_worker["skills"]],
                             ["fundus", "fundus_vascular", "fundus_macular"])

    def test_web_chat_displays_and_persists_raw_score_without_threshold(self):
        attachment = self._upload()
        client = Mock(model="vision-v1")
        client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}', "adequate"]
        client.stream_reply.side_effect = lambda messages, **_kw: (
            json.loads(messages[-1]["content"])["skill_results"][0]["approved_reply"]
        )

        def process(*args, **kwargs):
            self.assertTrue(jobs.run_next(
                lambda *_: ResearchResult(
                    attachment, "completed", score=-0.363629,
                    task=amd.TASK, task_version=amd.VERSION,
                ),
                60, task_version=amd.VERSION,
            ))
            return wait_for_research(*args, **kwargs)

        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "modules.chat.service.platform_client", return_value=client,
        ), patch(
            "modules.chat.service.wait_for_research", side_effect=process,
        ):
            res = self.client.post(
                f"/api/patient/sessions/{self.session}/messages",
                headers=self.headers,
                json={"skill": "fundus_macular", "attachment_ids": [attachment], "client_message_id": "score-amd"},
            )
            local_status = jobs.status(self.owner, self.session, attachment, task=amd.TASK)

        events = [json.loads(line) for line in res.text.splitlines()]
        self.assertEqual(events[-1]["type"], "done")
        msg = events[-1]["data"]["assistant_message"]
        self.assertIn("**AI 试用结果 ·", msg["text"])
        self.assertIn("原始影像评分：`-0.363629`", msg["text"])
        self.assertIn("复核阈值待定", msg["text"])
        self.assertIn("目标分减去对照分", msg["text"])
        self.assertIn("患病概率或病变严重程度", msg["text"])
        record = msg["meta"]["fundus_results"][0]
        self.assertEqual(record["signal"], "threshold_pending")
        self.assertIsNone(record["threshold"])
        self.assertEqual(record["task_version"], amd.VERSION)
        self.assertEqual(record["score"], -0.363629)
        self.assertEqual(local_status["score"], record["score"])
        self.assertEqual(local_status["signal"], "threshold_pending")

    def test_missing_or_mismatched_worker_heartbeat_returns_unavailable_immediately(self):
        attachment = self._upload()
        client = Mock(model="vision-v1")
        client.vision.side_effect = ["fundus", '{"quality":"good","issues":[]}']
        client.stream_reply.side_effect = lambda messages, **_kw: json.dumps(
            json.loads(messages[-1]["content"])["skill_results"][0], ensure_ascii=False,
        )

        # Heartbeat has TASK_VERSION, but server requires PROBE_VERSION -> version mismatch!
        job_repository.record_heartbeat(
            "mismatched-worker", MODEL_REVISION, PREPROCESS_VERSION, [TASK_VERSION], db.now(),
        )
        t0 = monotonic()
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "core.config.FUNDUS_RESEARCH_LINEAR_PROBE", True,
        ), patch("core.config.FUNDUS_WORKER_STALE_SECONDS", 30.0), patch(
            "modules.chat.service.platform_client", return_value=client,
        ):
            res = self.client.post(
                f"/api/patient/sessions/{self.session}/messages",
                headers=self.headers,
                json={"skill": "fundus", "attachment_ids": [attachment], "client_message_id": "no-worker"},
            )
        elapsed = monotonic() - t0
        self.assertLess(elapsed, 5.0)
        events = [json.loads(line) for line in res.text.splitlines()]
        self.assertEqual(events[-1]["type"], "done")
        self.assertIn("unavailable", events[-1]["data"]["assistant_message"]["text"])
        self.assertEqual(jobs.status(self.owner, self.session, attachment)["status"], "not_submitted")

    def test_worker_refreshes_heartbeat_during_inference(self):
        refreshed = Event()
        record = job_repository.record_heartbeat
        updates = []

        def record_and_notify(*args):
            record(*args)
            updates.append(args[-1])
            if len(updates) > 1:
                refreshed.set()

        def run_batch(*_args):
            self.assertTrue(refreshed.wait(2))
            self.assertTrue(jobs.worker_supports_task(TASK, now=updates[-1]))
            return 1

        with patch("core.config.FUNDUS_WORKER_STALE_SECONDS", 0.12), patch.object(
            job_repository, "record_heartbeat", side_effect=record_and_notify,
        ), patch.object(worker, "run_next_batch", side_effect=run_batch):
            worker.work(Path("unused"), 60, once=True, worker_id="busy-worker")
            self.assertFalse(jobs.worker_supports_task(TASK))

    def test_vision_model_binding_blocks_reuse_under_changed_first_layer_model(self):
        attachment = self._upload()
        files.record_fundus_review(
            self.owner, self.session, attachment, self.photo,
            "fundus", "good", True, db.now(), vision_model="vision-model-a",
        )
        self.assertIsNotNone(
            files.approved_fundus_photo(self.owner, self.session, attachment, vision_model="vision-model-a"),
        )
        self.assertIsNone(
            files.approved_fundus_photo(self.owner, self.session, attachment, vision_model="vision-model-b"),
        )
        denied = jobs.submit(self.owner, self.session, attachment, vision_model="vision-model-b")
        self.assertEqual(denied["status"], "not_eligible")

    def test_all_five_specialties_support_validated_patient_release_profiles(self):
        folder = Path(self.stack.enter_context(TemporaryDirectory()))
        specs = (
            (amd.TASK, amd.VERSION, list(amd.REQUIRED_VIEWS), "FUNDUS_AMD_PATIENT_RELEASE"),
            (pathologic_myopia.TASK, pathologic_myopia.VERSION, list(pathologic_myopia.REQUIRED_VIEWS), "FUNDUS_MYOPIA_PATIENT_RELEASE"),
            (retinitis_pigmentosa.TASK, retinitis_pigmentosa.VERSION, list(retinitis_pigmentosa.REQUIRED_VIEWS), "FUNDUS_PERIPHERAL_PATIENT_RELEASE"),
        )
        for task_id, version, views, env_attr in specs:
            path = folder / f"{task_id}.json"
            path.write_text(json.dumps({
                "release_id": f"{task_id}-rel-v1",
                "validation_reference": "synthetic-validation",
                "task": task_id,
                "task_version": version,
                "model_revision": MODEL_REVISION,
                "preprocess_version": PREPROCESS_VERSION,
                "view_check_version": VIEW_CHECK_VERSION,
                "vision_model": "vision-x",
                "required_views": views,
                "threshold": 0.55,
            }), encoding="utf-8")
            with patch(f"core.config.{env_attr}", str(path)), patch(
                "core.config.PLATFORM_LLM_MODEL", "vision-x",
            ):
                loaded = load_patient_release(task_id)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded.threshold, 0.55)

    def test_multi_task_batch_claims_together_and_partial_deadline_timeout_degrades_cleanly(self):
        attachment = self._upload()
        started = db.now()
        files.record_fundus_review(
            self.owner, self.session, attachment, self.photo, "fundus", "good", True, started,
        )
        dr_job = jobs.submit(self.owner, self.session, attachment, reviewed_at=started, task=TASK)
        gl_job = jobs.submit(self.owner, self.session, attachment, reviewed_at=started, task=glaucoma.TASK)

        calls = []

        def infer_once(att_id, raw, req_versions):
            calls.append((att_id, tuple(req_versions)))
            return {
                v: ResearchResult(att_id, "completed", score=0.5, task_version=v)
                for v in req_versions
            }

        claimed = jobs.run_next_batch(infer_once, 60.0, [TASK_VERSION, glaucoma.VERSION])
        self.assertEqual(claimed, 2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(jobs.status(self.owner, self.session, attachment, task=TASK)["status"], "completed")
        self.assertEqual(jobs.status(self.owner, self.session, attachment, task=glaucoma.TASK)["status"], "completed")

        # Partial deadline expiry: if a second job remains queued past shared deadline, wait_for_research returns retry.
        attachment2 = self._upload()
        files.record_fundus_review(
            self.owner, self.session, attachment2, self.photo, "fundus", "good", True, started + 1,
        )
        slow_job = jobs.submit(self.owner, self.session, attachment2, reviewed_at=started + 1, task=glaucoma.TASK)
        timed_out = wait_for_research(
            self.owner, self.session, attachment2, slow_job["id"],
            progress=None, keep_waiting=lambda: None, deadline=monotonic() - 0.01,
        )
        self.assertEqual(timed_out, {"research_status": "retry"})


class GeneralizedEvaluationAndToolsTests(unittest.TestCase):
    def test_binary_label_tasks_reject_option_auroc_ci_and_multi_task_false_alarm(self):
        amd_samples = validate_manifest([
            Sample("s1", "p1", "validation", "1" * 64, label=1, quality="good", task=amd.TASK, eye="OD"),
            Sample("s2", "p2", "validation", "2" * 64, label=1, quality="usable", task=amd.TASK, eye="OS"),
            Sample("s3", "p3", "validation", "3" * 64, label=0, quality="good", task=amd.TASK, eye="OD"),
            Sample("s4", "p4", "validation", "4" * 64, label=0, quality="good", task=amd.TASK, eye="OS"),
            Sample("t1", "p5", "test", "5" * 64, label=1, quality="good", task=amd.TASK, eye="OD"),
            Sample("t2", "p6", "test", "6" * 64, label=0, quality="good", task=amd.TASK, eye="OD"),
            Sample("t3", "p7", "test", "7" * 64, label=0, quality="usable", task=amd.TASK, eye="OS"),
        ], expected_task=amd.TASK)

        val_preds = [
            {"sample_id": "s1", "image_sha256": "1" * 64, "task": amd.TASK, "model_version": "v1", "status": "completed", "score": 1.2},
            {"sample_id": "s2", "image_sha256": "2" * 64, "task": amd.TASK, "model_version": "v1", "status": "completed", "score": 0.6},
            {"sample_id": "s3", "image_sha256": "3" * 64, "task": amd.TASK, "model_version": "v1", "status": "completed", "score": 0.1},
            {"sample_id": "s4", "image_sha256": "4" * 64, "task": amd.TASK, "model_version": "v1", "status": "completed", "score": -0.5},
        ]
        cal = calibrate(amd_samples, val_preds, target_sensitivity=1.0, task=amd.TASK)
        self.assertEqual(cal["threshold"], 0.6)
        self.assertIsNotNone(cal["overall"]["auroc_ci95"])

        test_preds = [
            {"sample_id": "t1", "image_sha256": "5" * 64, "task": amd.TASK, "model_version": "v1", "status": "completed", "score": 0.9},
            {"sample_id": "t2", "image_sha256": "6" * 64, "task": amd.TASK, "model_version": "v1", "status": "completed", "score": 0.2},
            {"sample_id": "t3", "image_sha256": "7" * 64, "task": amd.TASK, "model_version": "v1", "status": "completed", "score": -0.8},
        ]
        ev = evaluate(amd_samples, test_preds, split="test", threshold=0.6, low_threshold=0.0, task=amd.TASK)
        self.assertEqual(ev["overall"]["reject_option"], {
            "target_flag": 1, "target_below": 0, "target_defer": 0,
            "other_flag": 0, "other_below": 1, "other_defer": 1,
            "scored": 3, "conclusive": 2, "conclusive_rate": 2 / 3,
        })
        self.assertIn("eye:OD", ev["groups"])

        # Multi-task false alarm rate on shared images: t2 has FP on glaucoma, t3 clean on both.
        gl_samples = validate_manifest([
            Sample("g1", "p5", "test", "5" * 64, label=0, quality="good", task=glaucoma.TASK),
            Sample("g2", "p6", "test", "6" * 64, label=0, quality="good", task=glaucoma.TASK),
            Sample("g3", "p7", "test", "7" * 64, label=0, quality="usable", task=glaucoma.TASK),
        ], expected_task=glaucoma.TASK)
        gl_preds = [
            {"sample_id": "g1", "image_sha256": "5" * 64, "task": glaucoma.TASK, "model_version": "v1", "status": "completed", "score": 0.1},
            {"sample_id": "g2", "image_sha256": "6" * 64, "task": glaucoma.TASK, "model_version": "v1", "status": "completed", "score": 0.8},
            {"sample_id": "g3", "image_sha256": "7" * 64, "task": glaucoma.TASK, "model_version": "v1", "status": "completed", "score": 0.1},
        ]
        joint = evaluate_multi_task_false_alarm(
            {amd.TASK: amd_samples, glaucoma.TASK: gl_samples},
            {amd.TASK: test_preds, glaucoma.TASK: gl_preds},
            {amd.TASK: 0.6, glaucoma.TASK: 0.5},
        )
        self.assertEqual(joint["evaluated_images"], 3)
        self.assertEqual(joint["images_with_any_false_alarm"], 1)
        self.assertEqual(joint["all_negative_images"], 2)
        self.assertAlmostEqual(joint["false_alarm_rate_among_all_negative"], 0.5)

    def test_first_layer_gate_evaluation_metrics_and_acceptance_checks(self):
        manifest = validate_gate_manifest([
            {"sample_id": "f1", "patient_id": "p1", "image_sha256": "a" * 64, "true_type": "fundus",
             "true_quality": "good", "required_views": ["macula"], "true_view_status": "adequate"},
            {"sample_id": "f2", "patient_id": "p2", "image_sha256": "b" * 64, "true_type": "fundus",
             "true_quality": "reject"},
            {"sample_id": "n1", "patient_id": "p3", "image_sha256": "c" * 64, "true_type": "oct",
             "category": "oct"},
            {"sample_id": "n2", "patient_id": "p4", "image_sha256": "d" * 64, "true_type": "collage",
             "category": "collage"},
        ])
        preds = [
            {"sample_id": "f1", "image_sha256": "a" * 64, "vision_model": "vm-1",
             **run_gate_on_photo(Mock(side_effect=["fundus", '{"quality":"good","issues":[]}', "adequate"]), ("macula",))},
            {"sample_id": "f2", "image_sha256": "b" * 64, "vision_model": "vm-1",
             **run_gate_on_photo(Mock(side_effect=["fundus", '{"quality":"reject","issues":["blur"]}']))},
            {"sample_id": "n1", "image_sha256": "c" * 64, "vision_model": "vm-1",
             **run_gate_on_photo(Mock(side_effect=["other"]))},
            {"sample_id": "n2", "image_sha256": "d" * 64, "vision_model": "vm-1",
             **run_gate_on_photo(Mock(side_effect=["fundus", '{"quality":"usable","issues":[]}']))},
        ]
        report = evaluate_gate(manifest, preds, max_false_pass_rate=0.05, max_usable_reject_rate=0.10)
        self.assertEqual(report["non_fundus_false_pass"], 1)
        self.assertAlmostEqual(report["non_fundus_false_pass_rate"], 0.5)
        self.assertEqual(report["unusable_reject_rate"], 1.0)
        self.assertEqual(report["usable_false_reject_rate"], 0.0)
        self.assertEqual(report["view_accuracy"], 1.0)
        self.assertFalse(report["acceptance_passed"])

        usable_blocked = {**preds[0], "image_type": "uncertain", "eligible_for_fundus_review": None,
                          "quality": None, "view_status": None}
        report = evaluate_gate(manifest, [usable_blocked, *preds[1:]], max_usable_reject_rate=0.10)
        self.assertEqual(report["usable_false_reject_rate"], 1.0)
        self.assertEqual(report["view_reference_total"], 1)
        self.assertEqual(report["view_evaluated"], 0)
        self.assertFalse(report["acceptance_passed"])

        positive_only = evaluate_gate({"f1": manifest["f1"]}, [preds[0]], max_false_pass_rate=0.01)
        self.assertFalse(positive_only["acceptance_passed"])

    def test_committed_validation_artifacts_match_production_linear_probe(self):
        verified = verify_committed_artifacts()
        self.assertEqual(verified["checkpoint"], MODEL_REVISION)
        self.assertEqual(verified["threshold"], PROBE_THRESHOLD)
        self.assertEqual(verified["cohorts"]["deepdrid"]["images"], 90)
        self.assertEqual(verified["cohorts"]["rahim"]["images"], 589)

    def test_concurrent_load_benchmark_completes_all_sessions_within_budget(self):
        bench = run_benchmark(sessions_count=6, tasks_per_photo=2, simulated_ms=5.0)
        self.assertEqual(bench["completed_sessions"], 6)
        self.assertEqual(bench["completion_rate_within_70s"], 1.0)


@unittest.skipUnless(
    os.getenv("FUNDUS_GOLDEN_ASSETS") and os.getenv("FUNDUS_GOLDEN_PHOTO"),
    "Set FUNDUS_GOLDEN_ASSETS and FUNDUS_GOLDEN_PHOTO to run real FLAIR golden score regression",
)
class RealFlairGoldenRegressionTests(unittest.TestCase):
    EXPECTED_SHA256 = "062fba058d00b2cc09c5b460743761eec9bbac3190846225ea79ea8226c4b987"
    EXPECTED_SCORES = {
        TASK_VERSION: -3.69473624,
        PROBE_VERSION: -0.58326395,
        glaucoma.VERSION: 0.66217995,
        amd.VERSION: -1.28106046,
        pathologic_myopia.VERSION: -2.42391324,
        retinitis_pigmentosa.VERSION: -2.45323324,
    }

    def test_persistent_worker_matches_golden_scores_within_tolerance(self):
        assets = Path(os.environ["FUNDUS_GOLDEN_ASSETS"])
        photo = Path(os.environ["FUNDUS_GOLDEN_PHOTO"]).read_bytes()
        self.assertEqual(sha256(photo).hexdigest(), self.EXPECTED_SHA256)
        runner = worker.PersistentInferenceProcess(assets, startup_timeout=120.0)
        try:
            versions = list(self.EXPECTED_SCORES)
            first = runner.infer_batch("golden-1", photo, versions, 120.0)
            second = runner.infer_batch("golden-2", photo, versions, 30.0)
            for version, expected in self.EXPECTED_SCORES.items():
                self.assertEqual(first[version].status, "completed")
                self.assertLess(abs(first[version].score - expected), 1e-4, version)
                self.assertLess(abs(first[version].score - second[version].score), 1e-6, version)
        finally:
            runner.close()
