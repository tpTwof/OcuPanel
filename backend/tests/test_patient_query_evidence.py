"""Regression tests for original-question evidence and bounded expansion."""

from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import call, patch

from support import config
from core.exceptions import ApplicationError
from modules.knowledge import patient_evidence, service


def article(item_id, text):
    return {"id": item_id, "title": "测试来源", "section": "症状", "url": "https://example.invalid/", "text": text}


class PatientQueryEvidenceTests(TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(config, RAG_ENABLED=True, RAG_PATIENT_HYBRID_ENABLED=False))

    def test_original_skips_expansion_and_is_reused_across_parallel_calls(self):
        query = "请核对「干眼」的常见表现。"
        dry_eye = article("nei-dry-eye-features", "干眼的常见表现。")
        search = patient_evidence.PatientEvidenceSearch(query)
        with patch.object(patient_evidence, "retrieve_patient_education", return_value=[dry_eye]) as lookup:
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(search.lookup, ("扩写候选", "另外一个方向")))
        lookup.assert_called_once_with(query, limit=8, raise_on_error=True)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["stages"], ["original"])
        self.assertEqual(results[0]["evidence"], [{**dry_eye, "stage": "original"}])

    def test_expansion_recovers_credible_alias_and_deduplicates_candidates(self):
        query = "请解释 CRVO 常见表现。"
        expansion = "视网膜中央静脉阻塞 常见表现"
        unrelated = article("other", "视网膜脱离和眼底体征。")
        crvo = article("nei-crvo-features", "视网膜中央静脉阻塞。")
        search = patient_evidence.PatientEvidenceSearch(query)
        with patch.object(patient_evidence, "retrieve_patient_education", side_effect=[
            [unrelated], [unrelated, crvo],
        ]) as lookup:
            self.assertTrue(search.lookup()["needs_expansion"])
            result = search.lookup(expansion)
            self.assertEqual(search.lookup("别的扩写"), result)
        self.assertEqual(lookup.call_args_list, [
            call(query, limit=8, raise_on_error=True), call(expansion, limit=12, raise_on_error=True),
        ])
        self.assertEqual(result["evaluated"], 2)
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["evidence"], [{**crvo, "stage": "expanded"}])

    def test_fabricated_terms_are_rejected_including_mixed_browse_requests(self):
        unrelated = article("other", "本文介绍眼科常见体征及眼底变化。")
        with patch.object(patient_evidence, "retrieve_patient_education", return_value=[unrelated]) as lookup:
            browse = patient_evidence.PatientEvidenceSearch("我想了解眼科相关的东西，有哪些科普主题可以先看？")
            self.assertEqual(browse.lookup("眼科体征")["status"], "overview")
            lookup.assert_not_called()
            for query in ("请核实 QZ-482 星栅格眼征有没有可靠出处",
                          "我想了解眼科，尤其想查「星栅格眼征」。"):
                with self.subTest(query=query):
                    result = patient_evidence.PatientEvidenceSearch(query).lookup("星栅格眼征 眼科体征")
                    self.assertEqual(result["status"], "no_match")
                    self.assertEqual(result["evidence"], [])
                    self.assertEqual(bool(result["topics"]), "想了解眼科" in query)

    def test_colloquial_symptoms_resolve_to_anchored_corpus_evidence(self):
        result = patient_evidence.PatientEvidenceSearch("眼睛像进了沙子，刷手机久了更明显").lookup("干眼症状")
        self.assertEqual(result["status"], "found")
        self.assertIn("nei-dry-eye-features", [entry["id"] for entry in result["evidence"]])

    def test_follow_up_uses_only_confirmed_reference(self):
        pending = patient_evidence.PatientEvidenceSearch("这个呢？")
        self.assertEqual(pending.lookup("干眼")["status"], "clarify")
        result = patient_evidence.PatientEvidenceSearch("这个呢？", referenced_question="干眼常见表现").lookup()
        self.assertEqual(result["status"], "found")

    def test_expansion_reuses_budget_for_distinct_candidates_and_returns_at_most_three(self):
        search = patient_evidence.PatientEvidenceSearch("请查「裂纹反射」有哪些常见表现")
        unrelated = [article(f"unrelated-{idx}", "与原问题无关") for idx in range(8)]
        relevant = [article(f"related-{idx}", "裂纹反射") for idx in range(8)]
        with patch.object(patient_evidence, "retrieve_patient_education", side_effect=[
            unrelated, [*unrelated, *relevant],
        ]):
            result = search.lookup("裂纹反射表现")
        self.assertEqual(result["evaluated"], 12)
        self.assertEqual(len(result["evidence"]), 3)

    def test_retrieval_failure_is_distinct_from_an_empty_result(self):
        with patch.object(service._patient_retriever(), "search", side_effect=OSError), self.assertLogs(
            service.logger, level="WARNING",
        ):
            with self.assertRaises(ApplicationError) as error:
                patient_evidence.PatientEvidenceSearch("干眼").lookup()
        self.assertEqual(error.exception.status_code, 503)
