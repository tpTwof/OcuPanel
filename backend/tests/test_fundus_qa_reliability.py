"""Isolation and task lifecycle checks against the published message contract."""

import io
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from PIL import Image

from test_chat_routes import ApiTestCase
from core import db
from modules.chat.image_review import ASSESS_QUALITY, CLASSIFY_IMAGE
from modules.files import repository as files_repository, service as files
from modules.fundus_research import amd, glaucoma, jobs, repository
from modules.fundus_research.chat import wait_for_research
from modules.fundus_research.flair import MODEL_REVISION, PREPROCESS_VERSION
from modules.fundus_research.service import ResearchResult, score_photos


class ReliabilityQA(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.headers = self.login_headers("verification-reliability-owner")
        self.session = self.new_session(self.headers)
        self.owner = files_repository.get_session(self.session)["user_id"]
        sample = io.BytesIO()
        Image.new("RGB", (80, 48), (27, 146, 81)).save(sample, "PNG")
        self.image = sample.getvalue()
        self.stack.enter_context(patch("core.config.FUNDUS_RESEARCH_ASSETS", "isolated-qa"))

    def new_session(self, headers):
        return self.client.post("/api/patient/sessions", headers=headers, json={}).json()["session"]["session_id"]

    def upload(self, *, approve=False):
        result = self.client.post(
            f"/api/patient/sessions/{self.session}/attachments", headers=self.headers,
            files={"files": ("reliability.png", self.image)},
        )
        self.assertEqual(result.status_code, 201)
        photo = result.json()["attachments"][-1]["attachment_id"]
        if approve:
            files.record_fundus_review(
                self.owner, self.session, photo, self.image, "fundus", "good", True, db.now(),
            )
        return photo

    def ref(self, photo):
        return self.owner, self.session, photo

    def task_count(self, photo):
        with db.connect() as conn:
            return conn.execute("SELECT count(*) FROM fundus_research_jobs WHERE attachment_id=?", (photo,)).fetchone()[0]

    def message(self, photo, *, skill="fundus_macular", headers=None, session=None):
        return self.client.post(
            f"/api/patient/sessions/{session or self.session}/messages",
            headers=self.headers if headers is None else headers,
            json={"skill": skill, "attachment_ids": [photo], "client_message_id": "stable-message-id"},
        )

    def test_q1_unauthenticated(self):
        photo = self.upload()
        self.assertEqual(self.message(photo, headers={}).status_code, 401)
        self.assertEqual(self.task_count(photo), 0)

    def test_q2_cross_account_attachment(self):
        photo = self.upload()
        other = self.login_headers("reliability-unrelated-account")
        self.assertEqual(self.message(photo, headers=other, session=self.new_session(other)).status_code, 404)
        self.assertEqual(self.task_count(photo), 0)

    def test_q3_mixed_task_concurrent_deduplication(self):
        photo = self.upload(approve=True)
        requested = [amd.TASK, glaucoma.TASK] * 6
        with ThreadPoolExecutor(6) as executor:
            outcomes = list(executor.map(lambda task: jobs.submit(*self.ref(photo), task=task), requested))
        for task in (amd.TASK, glaucoma.TASK):
            task_rows = [outcome for outcome in outcomes if outcome["task"] == task]
            self.assertEqual(len(task_rows), 6)
            self.assertEqual(len({row["id"] for row in task_rows}), 1)
        self.assertEqual(self.task_count(photo), 2)

    def test_q4_expired_lease_cannot_overwrite_new_score(self):
        photo = self.upload(approve=True)
        job_id = jobs.submit(*self.ref(photo), task=amd.TASK)["id"]
        now = db.now() + 1
        version = (amd.VERSION, MODEL_REVISION, PREPROCESS_VERSION)
        first = repository.claim(now, now + 5, *version)
        second = repository.claim(now + 6, now + 20, *version)
        self.assertEqual((first["attempt"], second["attempt"]), (1, 2))
        repository.finish(job_id, 2, "completed", None, .25, now + 7)
        repository.finish(job_id, 1, "completed", None, .99, now + 8)
        status = jobs.status(*self.ref(photo), task=amd.TASK)
        self.assertEqual((status["attempt"], status["status"], status["score"]), (2, "completed", .25))

    def test_q5_delete_while_running(self):
        photo = self.upload(approve=True)
        jobs.submit(*self.ref(photo), task=amd.TASK)

        def infer(sample_id, _):
            response = self.client.delete(f"/api/files/attachments/{sample_id}", headers=self.headers)
            self.assertLess(response.status_code, 300)
            return ResearchResult(sample_id, "completed", score=.25, task=amd.TASK, task_version=amd.VERSION)

        self.assertTrue(jobs.run_next(infer, 60, task_version=amd.VERSION))
        self.assertEqual(self.task_count(photo), 0)

    def test_q6_nonfinite_score_is_failed_and_empty(self):
        photo = self.upload(approve=True)
        jobs.submit(*self.ref(photo), task=amd.TASK)

        def infer(sample_id, photo_bytes):
            return score_photos([(sample_id, photo_bytes)], lambda _: [float("nan")])[0]

        self.assertTrue(jobs.run_next(infer, 60, task_version=amd.VERSION))
        status = jobs.status(*self.ref(photo), task=amd.TASK)
        self.assertEqual((status["status"], status["reason"], status["score"]), ("failed", "non_finite_score", None))

    def completed_message(self, photo):
        client = Mock(model="reliability-qa")
        client.vision.side_effect = lambda prompt, _: (
            "fundus" if prompt == CLASSIFY_IMAGE else
            '{"quality":"good","issues":[]}' if prompt == ASSESS_QUALITY else "adequate"
        )
        client.stream_reply.side_effect = lambda messages, **kwargs: (
            json.loads(messages[-1]["content"])["skill_results"][0]["approved_reply"]
        )
        infer = Mock(return_value=ResearchResult(photo, "completed", score=.51, task=amd.TASK, task_version=amd.VERSION))

        def process(*args, **kwargs):
            self.assertTrue(jobs.run_next(infer, 60, task_version=amd.VERSION))
            return wait_for_research(*args, **kwargs)

        self.stack.enter_context(patch("modules.chat.service.platform_client", return_value=client))
        self.stack.enter_context(patch("modules.chat.service.wait_for_research", side_effect=process))
        response = self.message(photo)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(json.loads(response.text.splitlines()[-1])["type"], "done")
        return response, infer

    def test_q7_exact_replay_keeps_single_score(self):
        photo = self.upload()
        response, infer = self.completed_message(photo)
        original = [json.loads(line) for line in response.text.splitlines()]
        replay = [json.loads(line) for line in self.message(photo).text.splitlines()]
        self.assertEqual(replay, [event for event in original if event["type"] != "progress_delta"])
        infer.assert_called_once()
        self.assertEqual(self.task_count(photo), 1)

    def test_q8_same_message_id_cannot_change_skill(self):
        photo = self.upload()
        _, infer = self.completed_message(photo)
        result = self.message(photo, skill="fundus_optic_disc")
        self.assertEqual(result.status_code, 200, result.text)
        events = [json.loads(line) for line in result.text.splitlines()]
        self.assertEqual([event["type"] for event in events], ["start", "error"])
        self.assertEqual(events[-1]["status"], 409)
        infer.assert_called_once()
        self.assertEqual(self.task_count(photo), 1)
