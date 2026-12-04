"""Opt-in QA comparing real FLAIR outputs across independent entry points."""

import json
import os
from hashlib import sha256
from math import isfinite
from pathlib import Path
from time import perf_counter
from unittest import skipUnless
from unittest.mock import Mock, patch

from test_chat_routes import ApiTestCase
from modules.chat.image_review import ASSESS_QUALITY, CLASSIFY_IMAGE
from modules.fundus_research import jobs, worker
from modules.fundus_research.catalog import PROMPT_TASKS
from modules.fundus_research.chat import wait_for_research
from modules.fundus_research.flair import FlairScorer
from modules.fundus_research.linear_probe import build_scorer


CASES = {
    "fundus_vascular": ("moderate_or_higher_dr", "regular", 0.2282363966360309),
    "fundus_optic_disc": ("glaucoma_optic_disc", "regular", None),
    "fundus_macular": ("amd_macular_findings", "regular", None),
    "fundus_myopia": ("pathologic_myopia_fundus", "regular", None),
    "fundus_peripheral": ("retinitis_pigmentosa_fundus", "widefield", None),
}


@skipUnless(os.getenv("FUNDUS_QA_ASSETS") and os.getenv("FUNDUS_QA_IMAGES"), "requires local QA inputs")
class RealInferenceQA(ApiTestCase):
    def test_real_cpu_repeatability_and_patient_output(self):
        import torch

        torch.set_num_threads(4)
        assets = Path(os.environ["FUNDUS_QA_ASSETS"])
        root = Path(os.environ["FUNDUS_QA_IMAGES"])
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        photos = {}
        hashes = set()
        for group in ("regular", "widefield"):
            photos[group] = []
            self.assertEqual(len(manifest[group]), 2)
            for entry in manifest[group]:
                photo = (root / entry["name"]).read_bytes()
                fingerprint = sha256(photo).hexdigest()
                self.assertEqual(fingerprint, entry["sha256"])
                self.assertNotIn(fingerprint, hashes)
                hashes.add(fingerprint)
                photos[group].append(photo)

        headers = self.login_headers("real-model-verification")
        session = self.client.post("/api/patient/sessions", headers=headers, json={}).json()["session"]["session_id"]
        from modules.files import repository as files_repository

        owner = files_repository.get_session(session)["user_id"]
        client = Mock(model="qa-real-model-vision-stub")
        client.vision.side_effect = lambda prompt, _: (
            "fundus" if prompt == CLASSIFY_IMAGE else
            '{"quality":"good","issues":[]}' if prompt == ASSESS_QUALITY else "adequate"
        )
        client.stream_reply.side_effect = lambda messages, **kwargs: (
            json.loads(messages[-1]["content"])["skill_results"][0]["approved_reply"]
        )
        measurements = {}
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", str(assets)), patch(
            "core.config.FUNDUS_RESEARCH_LINEAR_PROBE", True,
        ), patch("modules.chat.service.platform_client", return_value=client):
            for skill, (task, group, threshold) in CASES.items():
                with self.subTest(skill=skill):
                    samples = photos[group]
                    if task == "moderate_or_higher_dr":
                        score = build_scorer(FlairScorer(assets))
                    else:
                        model = FlairScorer(assets, extra_prompts=PROMPT_TASKS[task].prompts)

                        def score(images):
                            logits = model.logits(model.image_features(images))
                            return (logits[:, -1] - logits[:, -2]).tolist()

                    batch = score(samples)
                    single = [score([photo])[0] for photo in samples]
                    self.assertTrue(all(isfinite(value) for value in [*batch, *single]))
                    batch_error = max(abs(x - y) for x, y in zip(batch, single, strict=True))
                    self.assertLessEqual(batch_error, .0001)

                    response = self.client.post(
                        f"/api/patient/sessions/{session}/attachments", headers=headers,
                        files={"files": ("review-sample.jpg", samples[0])},
                    )
                    self.assertEqual(response.status_code, 201)
                    attachment = response.json()["attachments"][-1]["attachment_id"]

                    def process(*args, **kwargs):
                        started = perf_counter()
                        worker.work(assets, 60, once=True)
                        measurements[skill] = {"seconds": perf_counter() - started, "batch_error": batch_error}
                        return wait_for_research(*args, **kwargs)

                    with patch("modules.chat.service.wait_for_research", side_effect=process):
                        response = self.client.post(f"/api/patient/sessions/{session}/messages", headers=headers, json={
                            "skill": skill, "attachment_ids": [attachment], "client_message_id": f"real-{skill}",
                        })
                    self.assertEqual(response.status_code, 200, response.text)
                    events = [json.loads(line) for line in response.text.splitlines()]
                    self.assertEqual(events[-1]["type"], "done", response.text)
                    message = events[-1]["data"]["assistant_message"]
                    self.assertEqual(message["text"].count("影像评分"), 1)
                    metadata = message["meta"]
                    record = metadata["fundus_result"] if task == "moderate_or_higher_dr" else metadata["fundus_results"][0]
                    status = jobs.status(owner, session, attachment, task=task)
                    self.assertEqual(status["status"], "completed")
                    self.assertEqual((status["score"], status["threshold"]), (record["score"], threshold))
                    self.assertEqual(record["threshold"], threshold)
                    self.assertEqual(record["job_id"], status["id"])
                    for other, _, _ in CASES.values():
                        if other != task:
                            self.assertEqual(jobs.status(owner, session, attachment, task=other)["status"], "not_submitted")
                    api_error = abs(status["score"] - single[0])
                    self.assertLessEqual(api_error, .0001)
                    self.assertLessEqual(measurements[skill]["seconds"], 60)
                    measurements[skill]["api_error"] = api_error
        print(json.dumps(measurements, sort_keys=True), flush=True)
