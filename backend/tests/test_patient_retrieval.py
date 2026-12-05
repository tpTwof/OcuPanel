import asyncio
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import config
from modules.knowledge import service
from modules.knowledge.models import Chunk
from modules.knowledge.retrieval import Retriever, VectorIndex


class PatientRetrievalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(config, "RAG_ENABLED", True))
        self.enterContext(patch.object(config, "RAG_PATIENT_HYBRID_ENABLED", True))
        self.query = "睫毛根部结痂"
        self.baseline = service._patient_retriever().search(
            self.query, k=config.RAG_TOP_K, min_score=config.RAG_MIN_SCORE,
        )
        self.assertTrue(self.baseline)

    async def test_disabled_mode_skips_warmup(self):
        with patch.object(config, "RAG_PATIENT_HYBRID_ENABLED", False), patch.object(
            service, "prepare_patient_vector_index",
        ) as warm:
            async with service.patient_education_lifespan():
                self.assertEqual(service.retrieve_patient_education(self.query), self.baseline)
            warm.assert_not_called()

    async def test_failed_warmup_leaves_bm25_available(self):
        with patch.object(service, "prepare_patient_vector_index", side_effect=OSError), self.assertLogs(
            service.logger, level="WARNING",
        ) as logs:
            async with service.patient_education_lifespan() as warmup:
                await warmup
                self.assertEqual(service.retrieve_patient_education(self.query), self.baseline)
        self.assertIn("reason=warmup_failed", logs.output[0])

    async def test_serves_bm25_while_vector_warmup_is_blocked(self):
        started, release = threading.Event(), threading.Event()
        index = SimpleNamespace(chunks=service._patient_retriever().chunks)

        def blocked_warmup():
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("测试未及时释放预热")
            return index

        with patch.object(service, "prepare_patient_vector_index", side_effect=blocked_warmup):
            async with service.patient_education_lifespan() as warmup:
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 2))
                    self.assertFalse(warmup.done())
                    self.assertEqual(service.retrieve_patient_education(self.query), self.baseline)
                finally:
                    release.set()
                await asyncio.wait_for(warmup, timeout=2)
                self.assertIsNotNone(service._patient_hybrid)

    async def test_warmed_hybrid_serves_and_query_error_falls_back(self):
        index = SimpleNamespace(chunks=service._patient_retriever().chunks, store_namespace="patient-education")
        workers = []

        def warm_index():
            workers.append(threading.current_thread())
            return index

        def search_vector(*args):
            workers.append(threading.current_thread())
            return [{"id": "dense", "score": 0.99, "vector": 0.99}]

        with patch.object(service, "prepare_patient_vector_index", side_effect=warm_index) as warm, patch.object(
            Retriever, "_search_vector", side_effect=search_vector,
        ) as vector:
            async with service.patient_education_lifespan() as warmup:
                await warmup
                hits = service.retrieve_patient_education(self.query)
                self.assertIn("dense", [item["id"] for item in hits])
                self.assertIs(workers[0], workers[1])
                vector.side_effect = OSError
                with self.assertLogs(service.logger, level="WARNING") as logs:
                    self.assertEqual(service.retrieve_patient_education(self.query), self.baseline)
                self.assertIn("reason=search_failed", logs.output[0])
            warm.assert_called_once()
            self.assertIsNone(service._patient_hybrid)

    async def test_timeout_returns_bm25_without_queueing_vector_work(self):
        release = threading.Event()
        index = SimpleNamespace(chunks=service._patient_retriever().chunks)

        def blocked_search(*args):
            release.wait(timeout=3)
            return []

        with patch.object(service, "prepare_patient_vector_index", return_value=index), patch.object(
            Retriever, "_search_vector", side_effect=blocked_search,
        ) as vector, patch.object(config, "RAG_PATIENT_QUERY_TIMEOUT", 0.01):
            async with service.patient_education_lifespan() as warmup:
                await warmup
                try:
                    with self.assertLogs(service.logger, level="INFO") as logs:
                        self.assertEqual(await asyncio.to_thread(service.retrieve_patient_education, self.query),
                                         self.baseline)
                        self.assertEqual(service.retrieve_patient_education(self.query), self.baseline)
                    self.assertTrue(any("reason=timeout" in line for line in logs.output))
                    self.assertTrue(any("reason=busy" in line for line in logs.output))
                    vector.assert_called_once()
                finally:
                    release.set()


class PatientVectorSnapshotTests(unittest.TestCase):
    def test_snapshot_scope_and_model_revision(self):
        general = Chunk("general", "guideline", "眼科指南", "治疗", "指南正文")
        public = Chunk("public", "education", "患者科普", "症状", "科普正文")
        with tempfile.TemporaryDirectory() as directory, patch.object(config, "RAG_VECTOR_STORE_PATH", directory), \
                patch.object(VectorIndex, "_load"), patch.object(VectorIndex, "_encode_many", return_value=np.ones(
                    (1, 3), dtype=np.float32,
                )) as embed:
            general_index = VectorIndex([general])
            general_index.ensure()
            patient_index = VectorIndex([public], store_namespace="patient-education")
            patient_index.ensure()
            self.assertEqual(patient_index._store.query(np.ones(3), 5), ["public"])
            self.assertEqual(general_index._store.query(np.ones(3), 5), ["general"])
            embed.reset_mock()
            VectorIndex([public], store_namespace="patient-education").ensure()
            embed.assert_not_called()
            with patch.object(config, "RAG_VECTOR_REVISION", "another-revision"):
                VectorIndex([public], store_namespace="patient-education").ensure()
            embed.assert_called_once()

    def test_only_strong_vector_hits_are_used_without_bm25_candidates(self):
        index = SimpleNamespace(chunks=[])
        retriever = service.patient_hybrid_retriever(index)
        with patch.object(retriever, "_search_vector") as search_vector:
            gate = config.RAG_PATIENT_VECTOR_ONLY_GATE
            search_vector.return_value = [{"id": "related", "vector": gate - 0.01, "score": gate - 0.01}]
            self.assertEqual(retriever.search("科普"), [])
            search_vector.return_value = [{"id": "related", "vector": gate, "score": gate}]
            self.assertEqual(retriever.search("科普"), search_vector.return_value)
