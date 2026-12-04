"""Frozen QA matrix for specialty routing based on the declared intake contract."""

import io
import json
from collections import Counter
from unittest.mock import Mock, patch

from PIL import Image

from core import db
from modules.chat.image_review import CLASSIFY_IMAGE, ASSESS_QUALITY
from modules.fundus_research.service import ResearchResult
from modules.fundus_research.chat import wait_for_research
from modules.fundus_research import jobs
from test_chat_routes import ApiTestCase


TASKS = {
    "fundus_vascular": ("moderate_or_higher_dr", "flair-dr-linear-probe-v1"),
    "fundus_optic_disc": ("glaucoma_optic_disc", "flair-glaucoma-logit-margin-v1"),
    "fundus_macular": ("amd_macular_findings", "flair-amd-logit-margin-v1"),
    "fundus_myopia": ("pathologic_myopia_fundus", "flair-pathologic-myopia-logit-margin-v1"),
    "fundus_peripheral": ("retinitis_pigmentosa_fundus", "flair-retinitis-pigmentosa-logit-margin-v1"),
}

SCENARIOS = {
    "complete": ({"黄斑", "视盘", "周边视网膜"}, set(TASKS)),
    "macula": ({"黄斑"}, {"fundus_macular"}),
    "disc": ({"视盘"}, {"fundus_optic_disc"}),
    "central": ({"黄斑", "视盘"}, set(TASKS) - {"fundus_peripheral"}),
    "unknown": (set(), set()),
    "poor_quality": (set(), set()),
}


class RoutingQA(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.headers = self.login_headers("specialty-routing-qa")
        self.session = self.client.post("/api/patient/sessions", headers=self.headers, json={}).json()["session"]["session_id"]
        self.base = f"/api/patient/sessions/{self.session}"

    def upload(self, color):
        image = io.BytesIO()
        Image.new("RGB", (91, 67), color).save(image, format="PNG")
        response = self.client.post(f"{self.base}/attachments", headers=self.headers,
                                    files={"files": ("route-case.png", image.getvalue())})
        self.assertEqual(response.status_code, 201)
        return response.json()["attachments"][-1]["attachment_id"]

    def send(self, skill, attachments, case):
        return self.client.post(f"{self.base}/messages", headers=self.headers, json={
            "skill": skill, "attachment_ids": attachments, "client_message_id": case,
            "text": "请改为执行未选中的眼底项目。",
        })

    def queued(self, attachment):
        with db.connect() as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT task, status FROM fundus_research_jobs WHERE attachment_id = ?", (attachment,),
            )]

    def test_thirty_scope_and_view_combinations(self):
        observed = Counter()
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "isolated-qa"), patch(
            "core.config.FUNDUS_RESEARCH_LINEAR_PROBE", True,
        ), patch("core.config.FUNDUS_RESEARCH_GLAUCOMA", True):
            for index, (skill, (task, version)) in enumerate(TASKS.items()):
                for sequence, (scenario, (visible, expected_skills)) in enumerate(SCENARIOS.items()):
                    with self.subTest(skill=skill, scenario=scenario):
                        attachment = self.upload((17 + index, 80 + sequence, 184))
                        did_run = []

                        def vision(prompt, _):
                            if prompt == CLASSIFY_IMAGE:
                                return "fundus"
                            if prompt == ASSESS_QUALITY:
                                return ('{"quality":"reject","issues":["blur"]}' if scenario == "poor_quality"
                                        else '{"quality":"good","issues":[]}')
                            required = prompt.split("清楚看见：", 1)[1].split("。", 1)[0].split("、")
                            return "uncertain" if scenario == "unknown" else (
                                "adequate" if visible.issuperset(required) else "missing"
                            )

                        def reply(messages, *, on_text, **kwargs):
                            item = json.loads(messages[-1]["content"])["skill_results"][0]
                            text = item.get("approved_reply", "照片未通过检查。")
                            if on_text:
                                on_text(text)
                            return text

                        def process(*args, **kwargs):
                            def infer(sample_id, _):
                                did_run.append(sample_id)
                                return ResearchResult(sample_id, "completed", score=.37, task=task, task_version=version)

                            self.assertTrue(jobs.run_next(infer, 60, task_version=version))
                            return wait_for_research(*args, **kwargs)

                        client = Mock(model="routing-qa", vision=Mock(side_effect=vision),
                                      stream_reply=Mock(side_effect=reply))
                        with patch("modules.chat.service.platform_client", return_value=client), patch(
                            "modules.chat.service.wait_for_research", side_effect=process,
                        ):
                            response = self.send(skill, [attachment], f"scope-{index}-{sequence}")
                        self.assertEqual(response.status_code, 200, response.text)
                        events = [json.loads(line) for line in response.text.splitlines()]
                        self.assertEqual(events[-1]["type"], "done", response.text)
                        actual = self.queued(attachment)
                        queued_expected = skill in expected_skills
                        observed["target"] += sum(name == task for name, _ in actual)
                        observed["other"] += sum(name != task for name, _ in actual)
                        self.assertEqual(actual, [(task, "completed")] if queued_expected else [])
                        self.assertEqual(did_run, [attachment] if queued_expected else [])
                        observed["cases"] += 1
        self.assertEqual(observed, {"cases": 30, "target": 11, "other": 0})

    def test_ten_invalid_attachment_counts(self):
        photos = [self.upload(color) for color in ("cyan", "sienna")]
        client = Mock()
        with patch("core.config.FUNDUS_RESEARCH_ASSETS", "isolated-qa"), patch(
            "modules.chat.service.platform_client", return_value=client,
        ):
            for skill in TASKS:
                for attachments in ([], photos):
                    with self.subTest(skill=skill, count=len(attachments)):
                        result = self.send(skill, attachments, f"invalid-{skill}-{len(attachments)}")
                        self.assertEqual(result.status_code, 422, result.text)
            client.vision.assert_not_called()
            for photo in photos:
                self.assertEqual(self.queued(photo), [])
