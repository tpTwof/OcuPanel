"""知识检索入口：为解释文字提供带出处的科普条款。

检索只服务"解释"：条款可以用来转述检查项目的用途、说明常见表现，但分级、
时限、去向与自护条件由 `modules/chat` 的已发布规则给出。检索失败时只少一段
解释，不影响行动卡交付。
"""

from __future__ import annotations

from functools import lru_cache
import logging
from typing import TYPE_CHECKING, Any

import threading
import sys

from core import config
from modules.knowledge.metadata import source_material_type
from modules.knowledge.models import SourcedChunk

if TYPE_CHECKING:
    from modules.knowledge.retrieval import Retriever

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


def retrieve_patient_education(query: str) -> list[dict[str, Any]]:
    """检索带公开出处的症状和病因条款，使用本地索引。"""
    if not config.RAG_ENABLED or not query:
        return []
    try:
        return _patient_retriever().search(query, k=config.RAG_TOP_K, min_score=config.RAG_MIN_SCORE)
    except Exception as error:
        logger.warning("patient_education_retrieval_failed error_type=%s", type(error).__name__)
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
