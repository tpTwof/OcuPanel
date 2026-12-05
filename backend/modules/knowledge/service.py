"""知识检索入口：为解释文字提供带出处的科普条款。

条款用于解释检查项目的用途和常见表现。在线 Agent 根据问询与建议模板生成
紧急程度、时限、去向和自护措施。向量通道不可用时继续提供 BM25 科普检索。
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import lru_cache
from time import perf_counter
from typing import TYPE_CHECKING, Any

from core import config
from core.exceptions import ApplicationError
from modules.knowledge.metadata import source_material_type
from modules.knowledge.models import SourcedChunk

if TYPE_CHECKING:
    from modules.knowledge.retrieval import Retriever, VectorIndex

_RETRIEVERS: dict[bool, "Retriever"] = {}
_RETRIEVER_LOCK = threading.Lock()
logger = logging.getLogger(__name__)


def get_retriever(graph_enabled: bool | None = None) -> "Retriever":
    from modules.knowledge.retrieval import Retriever

    enabled = config.GRAPH_RAG_ENABLED if graph_enabled is None else graph_enabled
    with _RETRIEVER_LOCK:
        if enabled not in _RETRIEVERS:
            _RETRIEVERS[enabled] = Retriever.from_corpus(graph_enabled=enabled)
        return _RETRIEVERS[enabled]


@lru_cache(maxsize=1)
def _patient_retriever() -> "Retriever":
    from modules.knowledge.retrieval import Retriever

    # 公共症状和病因说明单独排名，避免处置、草稿和诊疗指南占用召回名额。
    passages = [
        chunk for chunk in get_retriever(graph_enabled=False).chunks
        if isinstance(chunk, SourcedChunk)
        and (chunk.material_type or source_material_type(chunk.source)) == "patient_education"
        and chunk.review_status != "draft" and chunk.url.startswith("https://")
        and any(term in chunk.section.lower() for term in ("symptoms", "causes", "症状", "病因"))
    ]
    return Retriever(passages, mode="bm25")


def prepare_patient_vector_index() -> "VectorIndex":
    """在启动或离线构建时，仅为患者科普条款构建和预热索引。"""
    from modules.knowledge.retrieval import VectorIndex

    index = VectorIndex(_patient_retriever().chunks, store_namespace="patient-education")
    index.ensure()
    index.search("眼健康科普", k=1)
    return index


def patient_hybrid_retriever(index: "VectorIndex") -> "Retriever":
    from modules.knowledge.retrieval import Retriever

    return Retriever(index.chunks, mode="hybrid", vector_index=index,
                     vector_only_gate=config.RAG_PATIENT_VECTOR_ONLY_GATE)


class _PatientHybridSearch:
    def __init__(self, index: "VectorIndex", executor: ThreadPoolExecutor) -> None:
        self.retriever = patient_hybrid_retriever(index)
        self.executor = executor
        self.slot = threading.BoundedSemaphore(1)

    def search(self, query: str, options: dict[str, Any]) -> list[dict[str, Any]] | None:
        # 超时的本地推理只能等它自行结束。它占用槽位期间，后续请求直接走 BM25。
        if not self.slot.acquire(blocking=False):
            logger.info("patient_education_fallback reason=busy")
            return None
        try:
            future = self.executor.submit(self.retriever.search, query, **options)
        except RuntimeError:
            self.slot.release()
            raise
        future.add_done_callback(lambda _: self.slot.release())
        return future.result(timeout=config.RAG_PATIENT_QUERY_TIMEOUT)


_patient_hybrid: _PatientHybridSearch | None = None


async def _warm_patient_hybrid(executor: ThreadPoolExecutor) -> None:
    global _patient_hybrid

    started = perf_counter()
    try:
        loop = asyncio.get_running_loop()
        index = await loop.run_in_executor(executor, prepare_patient_vector_index)
        _patient_hybrid = _PatientHybridSearch(index, executor)
        logger.info("patient_education_index_ready passages=%d latency_ms=%.1f",
                    len(index.chunks), (perf_counter() - started) * 1000)
    except Exception as error:
        logger.warning("patient_education_fallback reason=warmup_failed error_type=%s",
                       type(error).__name__)


@asynccontextmanager
async def patient_education_lifespan():
    global _patient_hybrid

    if not (config.RAG_ENABLED and config.RAG_PATIENT_HYBRID_ENABLED):
        yield None
        return

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="patient-rag")
    warmup = asyncio.create_task(_warm_patient_hybrid(executor))
    try:
        # 冷启动先可服务，索引就绪前检索使用 BM25。
        yield warmup
    finally:
        warmup.cancel()
        await asyncio.gather(warmup, return_exceptions=True)
        _patient_hybrid = None
        executor.shutdown(wait=False, cancel_futures=True)


def retrieve_patient_education(query: str, *, limit: int | None = None,
                               raise_on_error: bool = False) -> list[dict[str, Any]]:
    """检索带公开出处的症状和病因条款，使用本地索引。"""
    if not config.RAG_ENABLED or not query or not query.strip():
        return []
    started = perf_counter()
    options = {"k": config.RAG_TOP_K if limit is None else limit, "min_score": config.RAG_MIN_SCORE}
    hybrid = _patient_hybrid
    if config.RAG_PATIENT_HYBRID_ENABLED and hybrid is not None:
        try:
            hits = hybrid.search(query, options)
            if hits is not None:
                logger.info("patient_education_search mode=hybrid hits=%d latency_ms=%.1f",
                            len(hits), (perf_counter() - started) * 1000)
                return hits
        except TimeoutError:
            logger.warning("patient_education_fallback reason=timeout")
        except Exception as error:
            logger.warning("patient_education_fallback reason=search_failed error_type=%s",
                           type(error).__name__)
    try:
        hits = _patient_retriever().search(query, **options)
        logger.info("patient_education_search mode=bm25 hits=%d latency_ms=%.1f",
                    len(hits), (perf_counter() - started) * 1000)
        return hits
    except Exception as error:
        logger.warning("patient_education_retrieval_failed error_type=%s", type(error).__name__)
        if raise_on_error:
            raise ApplicationError(503, "科普资料暂时无法检索") from error
        return []


def retrieve_with_status(
    query: str,
    boost: str = "",
    *,
    graph_enabled: bool | None = None,
    disease: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """检索条款并返回状态。

    返回的 `result` 区分 found / empty / disabled / error：调用方据此决定是
    "解释没找到条款"还是"检索本身坏了"，两者不能混成一件事。
    """
    if not config.RAG_ENABLED:
        return [], {"result": "disabled", "graph": "disabled"}
    enabled = config.GRAPH_RAG_ENABLED if graph_enabled is None else graph_enabled
    graph = "unavailable" if enabled else "disabled"
    try:
        retriever = get_retriever(enabled)
        if retriever.graph_available:
            graph = "ready"
        evidence = retriever.search(
            query, k=config.RAG_TOP_K, min_score=config.RAG_MIN_SCORE,
            boost=boost, disease=disease,
        )
    except Exception as exc:  # noqa: BLE001 - 检索失败不该让整条链路 500
        print(f"[RAG] 检索失败，本次不注入证据：{exc}", file=sys.stderr)
        return [], {"result": "error", "graph": graph}
    return evidence, {"result": "found" if evidence else "empty", "graph": graph}
