"""Offline regression cases for the second-layer research workflow."""

import io
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from PIL import Image

from test_chat_routes import ApiTestCase
from core import db
from core.exceptions import ApplicationError
from modules.chat.image_review import CLASSIFY_IMAGE
from modules.chat.tools import TurnTools
from modules.files import repository, service as files
from modules.fundus_research.evaluation import Sample, evaluate, validate_manifest
from modules.fundus_research.service import TASK, UnreadablePhoto, check_attachment, score_photos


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
        client = Mock()
        client.vision.side_effect = lambda prompt, _: (
            "fundus" if prompt == CLASSIFY_IMAGE else f'{{"quality":"{quality}","issues":[]}}'
        )
        return TurnTools(self.owner, self.session, client).inspect_image(attachment_id)

    def test_clear_and_usable_pass_the_same_unmodified_original(self):
        for quality, score, signal in (
            ("good", 0.42, "meets_threshold"), ("usable", 0.18, "below_threshold"),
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

    def test_enabled_chat_research_runs_only_for_a_current_approved_review(self):
        attachment = self._upload()
        scorer = Mock(return_value=[0.42])
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "assets"), patch(
            "modules.fundus_research.chat._scorer", return_value=scorer,
        ):
            self._inspect(attachment, "usable")
            scorer.assert_called_once_with([self.original])
            with db.connect() as conn:
                result = conn.execute("SELECT status, score FROM file_fundus_research_results").fetchone()
            self.assertEqual(tuple(result), ("completed", 0.42))
            self._inspect(attachment, "reject")
            scorer.assert_called_once()
            with db.connect() as conn:
                result = conn.execute("SELECT status FROM file_fundus_research_results").fetchone()
            self.assertIsNone(result)


class ResearchOutputTests(unittest.TestCase):
    def test_threshold_boundaries_and_non_finite_scores(self):
        samples = [(str(i), bytes([i])) for i in range(5)]
        scores = [.29, .30, .42, float("nan"), float("inf")]
        result = score_photos(samples, Mock(return_value=scores), .30)
        self.assertEqual([row.signal for row in result],
                         ["below_threshold", "meets_threshold", "meets_threshold", None, None])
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
