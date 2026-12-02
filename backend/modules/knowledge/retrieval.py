"""为本地文章和指南条款建立 BM25 与向量索引，融合启用的检索通道并返回证据。"""

from __future__ import annotations

import json
import math
import re
import sys
import threading
from dataclasses import asdict
from collections import Counter
from modules.knowledge.graphrag import GraphRetriever
from modules.knowledge.graphrag.builder import SEED_NAME
from modules.knowledge.corpus import content_digest, load_guideline, evidence_chunks
from modules.knowledge.chroma_store import ChromaVectorStore
from modules.knowledge.metadata import (
    APPLICABILITY_LABELS,
    MATERIAL_TYPE_LABELS,
    REVIEW_STATUS_LABELS,
    matches_case_disease,
    resolve_material_type,
    resolve_review_status,
)
from modules.knowledge.graphrag.retriever import query_regions
from modules.knowledge.models import Chunk, SourcedChunk
from pathlib import Path

import numpy as np

from core import config
# 语料是数据而非代码，放在 backend/data/knowledge/corpus，便于直接编辑与审阅；
# 路径常量在 modules/knowledge/paths.py，不随检索代码搬迁而移动。
from modules.knowledge.paths import CORPUS_DIR
# Markdown 草稿语料，标题里自带「示例语料」声明。以前一旦收录了正式条款就把它们
# 整份丢弃，结果全库只剩 2 条青光眼条款：报告要写的随访、目标眼压、视野判读
# 一句都查不到，Verifier 只能全部判无依据，最后只剩病例摘要。现在保留它们参与
# 检索，只把草稿身份标出来（见 draft_source），由页面与校验记录如实展示。
DEMO_SOURCES = {
    "glaucoma-aao-ppp.en.md", "glaucoma-diagnosis.md",
    "glaucoma-followup.md", "glaucoma-treatment.md",
}


def draft_source(source: str | None) -> bool:
    """该来源是否为未替换成权威原文的草稿语料。"""
    return bool(source) and (source in DEMO_SOURCES or source.endswith("-nei.md"))

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD = re.compile(r"[A-Za-z][A-Za-z0-9+\-.]*|\d+(?:\.\d+)?")
_H1 = re.compile(r"^#\s+.*$", re.M)




def detect_lang(text: str) -> str:
    """粗判语种：中文占比够高就算 zh，其余算 en。

    只为展示与阈值分组用，不参与打分——真正跨语言的能力来自向量。
    """
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return "zh" if cjk >= max(4, len(text) * 0.05) else "en"


def _tokenize(text: str) -> list[str]:
    """中文按 2-gram，英文/数字按词。够用且零依赖。"""
    tokens: list[str] = []
    for run in _CJK_RUN.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    tokens.extend(w.lower() for w in _ASCII_WORD.findall(text))
    return tokens


def _markdown_metadata(path: Path) -> dict[str, str]:
    """Markdown 语料同样标注材料类型与审核状态，避免草稿冒充正式条款。

    `*-nei.md` 是美国国家眼科研究所的公众教育材料（患者教育、待复核）；
    其余 Markdown（青光眼示例语料）是未替换成权威原文的草稿参考资料。
    病种范围按文件名登记，未登记的文件不限制病种。
    """
    stem = path.stem
    disease = ""
    if stem.startswith("glaucoma"):
        disease = "glaucoma"
    elif stem.startswith("diabetic-retinopathy"):
        disease = "diabetic_retinopathy"
    elif stem.startswith("macular-degeneration"):
        disease = "age_related_macular_degeneration"
    if stem.endswith("-nei"):
        return {"material_type": "patient_education", "review_status": "pending", "disease": disease}
    return {"material_type": "reference_text", "review_status": "draft", "disease": disease}


def load_chunks(corpus_dir: Path = CORPUS_DIR) -> list[Chunk]:
    """把 corpus 下的 Markdown 与 PDF 切成检索块。

    先用 Markdown 标题切出小节（LangChain 的 MarkdownHeaderTextSplitter），
    再按段落合并成不超过约 400 字的块：整段保留语义完整，过短的段落并到下一段，
    避免出现只剩标题行的噪声块。PDF 按页抽取文本后再用同一套规则切分。
    """
    from langchain_text_splitters import MarkdownHeaderTextSplitter

    splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=[("##", "section")], strip_headers=True,
    )
    chunks: list[Chunk] = []
    for path in sorted(corpus_dir.iterdir()):
        if path.suffix.lower() not in {".md", ".pdf"}:
            continue
        metadata = _markdown_metadata(path)
        for title, sections in _document_sections(path, splitter):
            for idx, (section, body) in enumerate(sections):
                for p_idx, para in enumerate(_pack_paragraphs(body)):
                    chunks.append(Chunk(
                        id=f"{path.stem}#{idx + 1}-{p_idx + 1}",
                        source=path.name,
                        title=title,
                        section=section,
                        text=para,
                        lang=detect_lang(f"{title} {section} {para}"),
                        material_type=metadata["material_type"],
                        review_status=metadata["review_status"],
                        disease=metadata["disease"],
                        content_hash=content_digest(para),
                    ))
    return chunks


def _document_sections(path: Path, splitter):
    """返回 [(文档标题, [(小节名, 正文)])]，Markdown 与 PDF 统一处理。"""
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = []
        for number, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append((f"第 {number} 页", text))
        yield path.stem, pages
        return

    raw = path.read_text(encoding="utf-8")
    title_match = re.search(r"^#\s+(.*)$", raw, re.M)
    title = title_match.group(1).strip() if title_match else path.stem
    # 去掉一级标题再切分，否则它会作为一个没有小节的「正文」块出现
    body = _H1.sub("", raw, count=1).strip()
    sections = [
        (doc.metadata.get("section") or "正文", doc.page_content.strip())
        for doc in splitter.split_text(body)
        if doc.page_content.strip()
    ]
    # 引用块（「> 示例语料…」这类说明）不是可引用的条款，丢掉避免噪声块
    sections = [(name, text) for name, text in sections
                if not text.lstrip().startswith(">")]
    if not sections and body:  # 没有二级标题时整篇作为一节
        sections = [("正文", body)]
    yield title, sections


def _pack_paragraphs(body: str) -> list[str]:
    """把小节正文拆成独立的段落块。

    MarkdownHeaderTextSplitter 会把同一小节内的段落用换行连成一个 doc：
    - 中文语料段落之间是空行分隔，可直接按空行还原；
    - 英文语料是软换行（段内换行不缩进），直接按行拆会把一句话切成碎片。
    先按空行分段，再对超长的段按句子边界拆分，保证每块语义完整。
    """
    packed: list[str] = []
    for paragraph in re.split(r"\n\s*\n", body):
        text = " ".join(line.strip() for line in paragraph.splitlines() if line.strip())
        if not text:
            continue
        for piece in _split_sentences(text):
            if packed and len(packed[-1]) < 60:
                packed[-1] = f"{packed[-1]} {piece}"
            else:
                packed.append(piece)
    return packed


def _split_sentences(text: str, limit: int = 320) -> list[str]:
    """按句号/问号/感叹号与中文句末标点切句，超长句再按逗号拆。"""
    units = [u for u in re.split(r"(?<=[.!?。！？])\s*", text) if u]
    out: list[str] = []
    for unit in units:
        while len(unit) > limit:
            cut = max(unit.rfind("，", 0, limit), unit.rfind(",", 0, limit),
                      unit.rfind("；", 0, limit), unit.rfind(";", 0, limit))
            if cut <= 0:
                cut = limit
            out.append(unit[:cut + 1].strip())
            unit = unit[cut + 1:].strip()
        if unit:
            out.append(unit)
    return out


class VectorIndex:
    """多语言向量索引：中文查询也能命中英文片段。

    刻意不引入 sentence-transformers —— 项目已装 transformers + torch，
    自己算 mean pooling 就够，少一个依赖、少一层版本冲突。
    e5 系列要求 query:/passage: 前缀，缺了会让相似度整体偏移几个点。

    首次检索才加载权重（约 470MB），之后矩阵常驻；查询侧只编码一次，CPU 上几十毫秒。
    """

    QUERY_PREFIX = "query: "
    PASSAGE_PREFIX = "passage: "

    def __init__(self, chunks: list[Chunk], model_name: str | None = None, *,
                 store_namespace: str | None = None) -> None:
        self.chunks = chunks
        self.model_name = model_name or config.RAG_VECTOR_MODEL
        self.store_namespace = store_namespace
        self._tokenizer = None
        self._model = None
        self._matrix: np.ndarray | None = None
        self._store: ChromaVectorStore | None = None
        self._lock = threading.Lock()

    def _load(self):
        from transformers import AutoModel, AutoTokenizer

        self._tokenizer = AutoTokenizer.from_pretrained(self.model_name, revision=config.RAG_VECTOR_REVISION)
        self._model = AutoModel.from_pretrained(self.model_name, revision=config.RAG_VECTOR_REVISION)
        self._model.eval()

    def _encode(self, texts: list[str]) -> np.ndarray:
        import torch

        batch = self._tokenizer(
            texts, padding=True, truncation=True, max_length=512, return_tensors="pt"
        )
        with torch.no_grad():
            hidden = self._model(**batch).last_hidden_state
        mask = batch["attention_mask"].unsqueeze(-1).float()
        pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
        pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)
        return pooled.cpu().numpy()

    def ensure(self) -> None:
        if self._matrix is not None:
            return
        with self._lock:
            if self._matrix is not None:
                return
            if self.store_namespace and not config.RAG_VECTOR_STORE_PATH:
                raise ValueError("Scoped vector indexes require a Chroma snapshot directory")
            self._load()
            texts = [f"{self.PASSAGE_PREFIX}{c.title}\n{c.section}\n{c.text}" for c in self.chunks]
            ids = [c.id for c in self.chunks]
            store = None
            if config.RAG_VECTOR_STORE_PATH:
                try:
                    store_path = Path(config.RAG_VECTOR_STORE_PATH)
                    if self.store_namespace:
                        store_path /= self.store_namespace
                    model_config = getattr(self._model, "config", None)
                    revision = getattr(model_config, "_commit_hash", None) or config.RAG_VECTOR_REVISION
                    store = ChromaVectorStore(
                        store_path, self._encode_many, self.model_name,
                        revision=revision, dimension=getattr(model_config, "hidden_size", None),
                    )
                    encoded = store.sync(ids, texts, [self._metadata(c) for c in self.chunks])
                    if encoded:
                        print(f"[RAG] Chroma 新编码 {encoded}/{len(ids)} 条", file=sys.stderr)
                    self._store = store
                    self._matrix = store.matrix(ids)
                    return
                except Exception as exc:  # noqa: BLE001 - 向量库不可用就退回内存编码
                    if self.store_namespace:
                        raise
                    print(f"[RAG] 向量库不可用，改用内存编码: {exc}", file=sys.stderr)
                    store = None
            self._matrix = self._encode_many(texts) if texts else np.empty((0, 0), dtype=np.float32)

    @staticmethod
    def _metadata(chunk: Chunk) -> dict:
        """写入 Chroma 的元数据。Chroma 只接受标量，缺失值用空串占位。

        条款级适用条件本身是对象，序列化为 JSON 字符串保存；检索结果仍从
        `Chunk`/`SourcedChunk` 取，不依赖从元数据反解。
        """
        meta = {"source": chunk.source, "title": chunk.title, "section": chunk.section,
                "lang": chunk.lang or "", "topic": chunk.topic or "",
                "material_type": chunk.material_type or "",
                "review_status": chunk.review_status or "",
                "content_hash": chunk.content_hash or ""}
        if isinstance(chunk, SourcedChunk):
            meta.update({key: getattr(chunk, key) or ""
                         for key in ("url", "version", "jurisdiction", "scope", "disease",
                                     "chinese_summary", "context", "supersedes", "superseded_by")})
            meta["applicability"] = json.dumps(chunk.applicability or {}, ensure_ascii=False)
        return meta

    def _encode_many(self, texts: list[str]) -> np.ndarray:
        """分批编码，避免一次喂入过多文本。"""
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        out = []
        for start in range(0, len(texts), 32):
            out.append(self._encode(texts[start:start + 32]))
        return np.vstack(out)

    def search(self, query: str, k: int, min_score: float = 0.0) -> list[dict]:
        if not self.chunks or k <= 0:
            return []
        self.ensure()
        vector = self._encode([f"{self.QUERY_PREFIX}{query}"])[0]
        # 交给 Chroma 的 ANN 索引取候选，再回到本类按阈值与地区过滤。
        # 候选数放宽到 k 的数倍，避免地区过滤后不足 k 条。
        candidates: list[int] | None = None
        if self._store is not None:
            try:
                order = self._store.query(vector, max(k * 6, 24))
                index_of = {chunk.id: i for i, chunk in enumerate(self.chunks)}
                candidates = [index_of[key] for key in order if key in index_of]
            except Exception as exc:  # noqa: BLE001 - ANN 失败就退回全量比较
                if self.store_namespace:
                    raise
                print(f"[RAG] Chroma 查询失败，退回全量比较：{exc}", file=sys.stderr)
        sims = self._matrix @ vector
        order = candidates if candidates is not None else sims.argsort()[::-1]
        regions = query_regions(query)
        results: list[dict] = []
        for idx in order:
            score = float(sims[idx])
            if score < min_score:
                break
            chunk = self.chunks[idx]
            if regions and isinstance(chunk, SourcedChunk) and chunk.jurisdiction not in regions | {"INT"}:
                continue
            item = asdict(chunk)
            item["score"] = round(score, 3)
            item["vector"] = round(score, 3)
            if draft_source(item.get("source")):
                item["draft"] = True
            results.append(item)
            if len(results) >= k:
                break
        return results


class Retriever:
    """BM25 / 多语言向量 / 两路 RRF 融合，三种模式共用同一个接口。

    - bm25   零依赖，中文查询查不到英文块（词面无交集）
    - vector 中文查询能命中英文块（语义空间对齐）
    - hybrid 两路各取宽召回，再用 RRF 合并（默认）

    为什么融合用 RRF 而不是分数加权：中英 BM25 的分数不可比（英文 token 密度
    只有中文的 1/3，长度归一后系统性偏高），向量分又是另一种量纲。排名融合只
    比名次，跨语种、跨检索器都不用调权重。
    """

    K1 = 1.5
    B = 0.75
    RELATIVE_FLOOR = 0.35

    def __init__(self, chunks: list[Chunk], mode: str | None = None,
                 graph: GraphRetriever | None = None, *,
                 vector_index: VectorIndex | None = None, vector_only_gate: float | None = None) -> None:
        self.chunks = chunks
        self._graph = graph
        self._postings: dict[str, list[tuple[int, int]]] = {}
        self._lens = []
        for idx, chunk in enumerate(chunks):
            tokens = _tokenize(f"{chunk.title} {chunk.section} {chunk.text}")
            self._lens.append(len(tokens))
            for token, freq in Counter(tokens).items():
                self._postings.setdefault(token, []).append((idx, freq))
        self._avgdl = (sum(self._lens) / len(self._lens)) if self._lens else 0.0

        total = max(len(chunks), 1)
        # 平滑 IDF：出现在越少块里的词越有区分度
        self._idf = {t: math.log((total + 1) / (len(hits) + 1)) + 1.0
                     for t, hits in self._postings.items()}

        self.mode = (mode or config.RAG_MODE).lower()
        self._vector_index = vector_index
        self._vector_only_gate = vector_only_gate
        self._vector_failed = False
        self._vector_lock = threading.Lock()

    @classmethod
    def from_corpus(
        cls,
        corpus_dir: Path = CORPUS_DIR,
        mode: str | None = None,
        graph_enabled: bool | None = None,
    ) -> 'Retriever':
        chunks = load_chunks(corpus_dir)
        paths = sorted((corpus_dir / "guidelines").glob("*.json"))
        if (corpus_dir / SEED_NAME).exists():
            paths.insert(0, corpus_dir / SEED_NAME)
        origins = {chunk.id: chunk.source for chunk in chunks}
        curated = []
        for path in paths:
            try:
                entries = evidence_chunks(load_guideline(path))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f"[RAG] 跳过无法加载的指南 {path.name}: {exc}", file=sys.stderr)
                continue
            for entry in entries:
                if entry.id in origins:
                    raise ValueError(f"Duplicate evidence ID {entry.id} in {origins[entry.id]} and {path}")
                origins[entry.id] = path
            curated.extend(entries)
        # 有正式条款替代的演示副本退出检索，避免同一内容出现两份来源：
        # NEI 的 AMD 主题已由 guidelines/nei-amd.json 正式收录，故排除其 .md 副本。
        # 青光眼与糖网的 .md 语料没有同等覆盖的正式条款（正式条款只讲诊断与分级，
        # 缺随访、目标眼压和视野判读），必须保留；否则报告写这些内容时无据可查，
        # 校验只能判为无依据，最终退化为病例摘要。保留时按草稿来源标注。
        if curated and any(chunk.id == "nei-amd-symptoms-and-exam" for chunk in curated):
            chunks = [chunk for chunk in chunks if chunk.source != "macular-degeneration-nei.md"]
        chunks += curated
        graph = None
        if graph_enabled is None:
            graph_enabled = config.GRAPH_RAG_ENABLED
        if graph_enabled:
            graph = GraphRetriever(config.GRAPH_STORE)
            try:
                graph.load_graph(corpus_dir=corpus_dir)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f"[GraphRAG] 图谱无法加载，使用原检索：{exc}", file=sys.stderr)
                graph = None
        return cls(chunks, mode=mode, graph=graph)

    @property
    def size(self) -> int:
        return len(self.chunks)

    @property
    def graph_available(self) -> bool:
        return self._graph is not None

    def _get_vector(self) -> VectorIndex | None:
        if self._vector_failed:
            return None
        if self._vector_index is None:
            with self._vector_lock:
                if self._vector_index is None and not self._vector_failed:
                    self._vector_index = VectorIndex(self.chunks)
        return self._vector_index

    def _search_vector(self, query: str, k: int, boost: str = "") -> list[dict]:
        index = self._get_vector()
        if index is None:
            return []
        q = f"{boost}\n{query}".strip() if boost else query
        try:
            return index.search(q, k=k, min_score=config.RAG_VECTOR_MIN_SCORE)
        except Exception as exc:  # noqa: BLE001 - 向量不可用时退回 BM25，不让整条链路挂掉
            if index.store_namespace:
                raise
            print(f"[RAG] 向量检索失败，本次退回 BM25：{exc}", file=__import__("sys").stderr)
            self._vector_failed = True
            return []

    def _search_bm25(self, query: str, k: int = 4, min_score: float = 0.35,
                     boost: str = "", boost_weight: float = 1.8) -> list[dict]:
        """返回按相关度排序的证据条目（dict，可直接进 JSON 响应）。

        boost: 该角色最关心的关键词，按 boost_weight 加权其 BM25 贡献，
        包括已出现在 query 中的词，避免通用病例词淹没当前病种主题。
        """
        # An interrogative alone supplies no topic for a clinical evidence match.
        query_tokens = set(_tokenize(query)) - {"是否"}
        boost_tokens = set(_tokenize(boost)) - {"是否"} if boost else set()
        if not query_tokens or not self.chunks:
            return []

        totals: dict[int, float] = {}
        for token in query_tokens | boost_tokens:
            if token not in self._postings:
                continue
            idf = self._idf[token] * (boost_weight if token in boost_tokens else 1.0)
            for idx, freq in self._postings[token]:
                norm = 1 - self.B + self.B * self._lens[idx] / self._avgdl
                score = idf * freq * (self.K1 + 1) / (freq + self.K1 * norm)
                totals[idx] = totals.get(idx, 0.0) + score
        regions = query_regions(query)
        scored = []
        for idx, score in totals.items():
            chunk = self.chunks[idx]
            if regions and isinstance(chunk, SourcedChunk) and chunk.jurisdiction not in regions | {"INT"}:
                continue
            if score > 0:
                scored.append((score, idx))

        if not scored:
            return []

        scored.sort(reverse=True)
        best = scored[0][0]
        floor = max(min_score, self.RELATIVE_FLOOR)

        results: list[dict] = []
        for raw, idx in scored[: max(k * 3, k)]:
            relative = raw / best if best else 0.0
            if relative < floor:
                continue
            item = asdict(self.chunks[idx])
            item["score"] = round(relative, 3)
            item["bm25"] = round(raw, 2)
            if draft_source(item.get("source")):
                item["draft"] = True
            results.append(item)
            if len(results) >= k:
                break
        return results

    def _rrf(self, ranked: list[tuple[str, list[dict]]], k: int) -> list[dict]:
        """Reciprocal Rank Fusion：只比名次，不比分数量纲。"""
        merged: dict[str, dict] = {}
        for source, items in ranked:
            for rank, item in enumerate(items, 1):
                entry = merged.get(item["id"])
                if entry is None:
                    entry = {**item, "_rrf": 0.0, "sources": []}
                    merged[item["id"]] = entry
                else:
                    # 两路都命中时要保留各自的原始分数，否则前端只能看到先出现那一路的
                    for key in ("bm25", "vector", "graph", "graph_path"):
                        if key in item and key not in entry:
                            entry[key] = item[key]
                entry["_rrf"] += 1.0 / (config.RAG_RRF_K + rank)
                if source not in entry["sources"]:
                    entry["sources"].append(source)
        if not merged:
            return []

        ordered = sorted(merged.values(), key=lambda x: x["_rrf"], reverse=True)[:k]
        best = ordered[0]["_rrf"] or 1.0
        results: list[dict] = []
        for entry in ordered:
            item = dict(entry)
            item["rrf"] = round(entry["_rrf"], 5)
            item["score"] = round(entry["_rrf"] / best, 3)
            item["sources"] = ",".join(sorted(entry["sources"]))
            results.append(item)
        return results

    def _balance_by_lang(
        self,
        items: list[dict],
        k: int,
        gate: bool = True,
    ) -> list[dict]:
        """按语言配额挑前 k 条，保证"两种语言同时进结果"。

        实测问题：中文查询下，中文块相似度 0.93、同主题英文块 0.85，
        多语言向量确实把两者拉近了，但 top-4 会被中文块占满，英文块一个都排不上。
        只做语义对齐不够，还得给每种语言留位置。

        门控 gate：只有该查询在语料里存在强相关命中（best cosine ≥ RAG_LANG_GATE）
        时才分位。否则无关查询会被硬塞进跨语言内容——实测"门诊预约流程"这类查询
        明明没有相关内容，best 只有 0.867，却因为配额把英文块塞到了第 3、4 位。

        规则：
        - 语料只有一种语言时直接返回（不浪费配额）；
        - 每种语言至少保留 k/语言数 个位置，剩下的按原始分数补齐；
        - 进入本函数前已过相似度阈值，所以不会把极不相关的块硬塞进来。
        """
        if not config.RAG_LANG_QUOTA or not gate or len(items) <= k:
            # 不分位也要守住每源上限（之前这里直接 return，导致同源 3 条漏网）
            return self._diversify(items, k, config.RAG_MAX_PER_SOURCE)

        groups: dict[str, list[dict]] = {}
        for item in items:
            groups.setdefault(item.get("lang") or "zh", []).append(item)
        if len(groups) < 2:
            return self._diversify(items, k, config.RAG_MAX_PER_SOURCE)

        per_lang = max(1, k // len(groups))
        per_source = config.RAG_MAX_PER_SOURCE
        picked: list[dict] = []
        seen: set[str] = set()
        counts: dict[str, int] = {}

        def take(item: dict) -> bool:
            src = item.get("source") or item.get("id")
            if per_source > 0 and counts.get(src, 0) >= per_source:
                return False
            counts[src] = counts.get(src, 0) + 1
            picked.append(item)
            seen.add(item["id"])
            return True

        # 第一轮：每种语言按配额各取 n 个
        for queue in groups.values():
            taken = 0
            for item in queue:
                if taken >= per_lang:
                    break
                if item["id"] in seen:
                    continue
                if take(item):
                    taken += 1

        # 第二轮：按分数补位，仍守每源上限
        for item in items:
            if len(picked) >= k:
                break
            if item["id"] not in seen:
                take(item)

        # 第三轮：语料太小、上限太紧导致凑不满 k 时，放宽上限补齐
        for item in items:
            if len(picked) >= k:
                break
            if item["id"] not in seen:
                picked.append(item)
                seen.add(item["id"])

        picked.sort(key=lambda x: x["score"], reverse=True)
        return picked[:k]

    def _gate_ok(self, vector_hits: list[dict]) -> bool:
        """查询级门控：语料里到底有没有强相关内容。

        不能逐项卡阈值——跨语言相关块（0.82–0.84）的分数比同语言无关块（0.867）
        还低，卡高会误杀跨语言内容，卡低会让无关查询也拿到配额。
        看最佳命中就干净了：相关查询 ≥0.918，无关查询 ≤0.867。
        """
        if not vector_hits:
            return False
        best = float(vector_hits[0].get("vector") or vector_hits[0].get("score") or 0.0)
        return best >= config.RAG_LANG_GATE

    def similarity(self, text_a: str, text_b: str) -> float:
        """两段文本的语义相似度（0–1）。

        给引用校验用作「假覆盖」判据：中文引文与英文证据没有共享 bigram，
        词面判据恒为 0，只能靠语义。bm25 模式下不加载向量模型，直接返回 0，
        此时守卫退化为词面判据（同语言语料仍然有效）。
        """
        if self.mode == "bm25":
            return 0.0
        index = self._get_vector()
        if index is None:
            return 0.0
        try:
            index.ensure()
            va, vb = index._encode([f"query: {text_a}", f"passage: {text_b}"])
            return float(va @ vb)
        except Exception as exc:  # noqa: BLE001 - 相似度算不出来不该影响校验主流程
            print(f"[RAG] 相似度计算失败：{exc}", file=__import__("sys").stderr)
            return 0.0

    def _diversify(
        self,
        items: list[dict],
        k: int,
        per_source: int | None = None,
    ) -> list[dict]:
        """限制同一份文档最多入选 per_source 条。

        病因：中文语料的随访主题有 6 个段落，分数全在 0.91–0.94，把 top-k 占满，
        英文块即使语义相关（0.85）也排到 12 名开外。同一文档的相邻段落本来就
        高度重复，限制每源条数既提高证据多样性，也给跨语言内容腾出位置。
        """
        if per_source is None:
            per_source = config.RAG_MAX_PER_SOURCE
        if per_source <= 0:
            return items
        kept: list[dict] = []
        dropped: list[dict] = []
        counts: dict[str, int] = {}
        for item in items:
            src = item.get("source") or item.get("id")
            if counts.get(src, 0) < per_source:
                counts[src] = counts.get(src, 0) + 1
                kept.append(item)
            else:
                dropped.append(item)
        if len(kept) < k:
            kept.extend(dropped[: k - len(kept)])
            kept.sort(key=lambda x: x["score"], reverse=True)
        # 必须截断：diversify 是过滤器，不截断会把 8 条塞给只要 4 条的调用方
        return kept[:k]

    def search(self, query: str, k: int = 4, min_score: float = 0.35,
               boost: str = "", boost_weight: float = 1.8,
               disease: str | None = None) -> list[dict]:
        """统一入口。模式由 RAG_MODE 控制，调用方无需关心。

        disease 给出时，按条款级病种范围过滤（未登记范围的条款视为通用），
        避免跨病种污染；明确登记为空集的来源（白内障相关）任何病种都不入选。
        """
        if k <= 0:
            return []
        hits = self._search_channels(query, k, min_score, boost, boost_weight)
        if disease:
            hits = [item for item in hits if matches_case_disease(item, disease)]
        return hits[:k]

    def _search_channels(self, query: str, k: int, min_score: float,
                         boost: str, boost_weight: float) -> list[dict]:
        if self._graph is not None:
            regions = query_regions(query)
            wide = max(k * 6, 20)
            graph_hits = []
            try:
                graph_hits = self._graph.search(query, k=wide)
            except (ValueError, KeyError, RuntimeError) as exc:
                print(f"[GraphRAG] 图检索失败，使用词面或向量结果：{exc}", file=sys.stderr)
            ranked = []
            if self.mode != "vector":
                ranked.append(("bm25", self._search_bm25(query, wide, min_score, boost, boost_weight)))
            if self.mode in ("hybrid", "vector"):
                ranked.append(("vector", self._search_vector(query, wide, boost)))
            if regions:
                ranked = [
                    (channel, [item for item in items if item.get("jurisdiction") in regions | {"INT"}])
                    for channel, items in ranked
                ]
            if graph_hits:
                ranked.append(("graph", graph_hits))
            gate = self._gate_ok(next((items for channel, items in ranked if channel == "vector"), []))
            merged = self._rrf(ranked, wide)
            return self._balance_by_lang(merged, k, gate=gate)

        # 向量那路要宽召回：跨语言内容天然排在同语言内容之后，取窄了根本进不了候选池
        wide = max(k * 6, 20)

        if self.mode == "vector":
            vector_hits = self._search_vector(query, wide, boost)
            gate = self._gate_ok(vector_hits)
            pool = self._diversify(vector_hits, wide)
            return self._balance_by_lang(pool, k, gate=gate)

        if self.mode == "hybrid":
            bm25_hits = self._search_bm25(
                query, k=max(k * 3, 12), min_score=min_score, boost=boost, boost_weight=boost_weight
            )
            vector_hits = self._search_vector(query, wide, boost)
            gate = self._gate_ok(vector_hits)
            if not vector_hits:
                return bm25_hits[:k]
            if not bm25_hits:
                if self._vector_only_gate is not None and vector_hits[0]["vector"] < self._vector_only_gate:
                    return []
                pool = self._diversify(vector_hits, wide)
                return self._balance_by_lang(pool, k, gate=gate)
            merged = self._rrf([("bm25", bm25_hits), ("vector", vector_hits)], wide)
            merged = self._diversify(merged, wide)
            return self._balance_by_lang(merged, k, gate=gate)

        return self._search_bm25(
            query, k=k, min_score=min_score, boost=boost, boost_weight=boost_weight
        )


def _applicability_text(item: dict) -> str:
    applicability = item.get("applicability") or {}
    if not isinstance(applicability, dict):
        return ""
    parts = [
        f"{APPLICABILITY_LABELS.get(key, key)}：{value}"
        for key, value in applicability.items() if value
    ]
    unknown = item.get("applicability_unknown") or []
    if unknown:
        parts.append("未核实（不能默认满足）：" + "、".join(
            APPLICABILITY_LABELS.get(key, key) for key in unknown))
    return "；".join(parts)


def format_evidence_entry(item: dict, number: int) -> str:
    provenance = " · ".join(item[key] for key in ("version", "jurisdiction", "scope") if item.get(key))
    section = f" · {item['section']}" if item.get("section") else ""
    citation = f"[{number}] 《{item.get('title', '')}》{section}（来源：{item.get('source', '')}）"
    material_type = resolve_material_type(item)
    review_status = resolve_review_status(item)
    labels = [MATERIAL_TYPE_LABELS[material_type], REVIEW_STATUS_LABELS[review_status]]
    applicability = _applicability_text(item)
    if applicability:
        labels.append(applicability)
    if item.get("superseded_by"):
        labels.append(f"已被 {item['superseded_by']} 替代")
    return "\n".join(filter(None, (
        citation, provenance, " · ".join(labels), item.get("text", ""),
    )))


def format_evidence_block(
    evidence: list[dict],
    numbers: dict[str, int] | None = None,
) -> str:
    """把证据条目拼成提示词里的一段，要求模型按编号引用。

    numbers: 全局编号表（id → 序号）。同一份报告的各病种分析使用相同编号，
    这样 Director 汇总时 [3] 指的永远是同一条资料。
    """
    if not evidence:
        return ""
    lines = ["\n\n【参考资料】以下片段来自本地知识库，是本病例唯一被允许引用的外部依据："]
    for i, item in enumerate(evidence, 1):
        number = numbers.get(item["id"], i) if numbers else i
        lines.append(format_evidence_entry(item, number))
    lines.append(
        "【引用要求】1) 凡结论依赖上述资料的，句末必须标注编号，例如「建议每 3–4 个月复查眼压 [2]」；"
        "2) 资料未覆盖的内容不要编造，直接写「资料未涵盖」；3) 不要在报告正文里复述资料原文。"
    )
    lines.append(
        "【条款状态】每条资料标注材料类型与审核状态。材料类型为患者教育、参考资料或草稿时，"
        "只能用于通俗解释，不能当作具体诊疗决策依据；审核状态不是「已完成」时，"
        "相应结论要保留不确定性，不能写成已核实结论。引用校验只确认正文与资料对应，"
        "不等于条款本身已通过临床审核。"
    )
    if any(item.get("scope") or item.get("applicability")
           or item.get("applicability_unknown") for item in evidence):
        lines.append(
            "【条款适用性】注明适用地区及场景，保留条款写明的前提与例外。"
            "标注「未核实（不能默认满足）」的适用条件没有在本次筛选中核对过，"
            "引用该条款的结论与建议必须把它写成前提，不能当作已经满足；"
            "检索关联仅用于定位资料，病例事实以输入所见为准。"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 门控自检
# ---------------------------------------------------------------------------
# 跨领域固定探针：挂号、停车费。与医学语料天然无关，用来测"门控会不会放错"。
_IRRELEVANT_PROBE = "患者姓名 联系方式 门诊预约流程 挂号窗口 停车收费标准"


def selfcheck_gate(retriever: "Retriever | None" = None, margin: float = 0.05) -> dict:
    """检查 RAG_LANG_GATE 是否仍适配当前模型与语料。

    这个阈值是标定值：换 embedding 模型、或语料大幅改动后，分数分布会漂移，
    门控会变成"常关"（跨语言配额永不触发，英文块进不来）或"常开"
    （无关查询也被塞跨语言内容）。所以启动时自己拿两条探针试一次，失配就告警。

    related 探针从语料自身取（第一个片段标题+小节），换语料也能自适应；
    irrelevant 用跨领域固定串。

    除了判断把 gate 夹在中间，还要看余量：夹住了但只差 0.01，等于没夹住——
    真实查询的分数会波动，margin 太薄时门控会随机开关。所以余量不足也告警。

    默认复用全局检索器单例（knowledge.service.get_retriever），免得为了自检
    再建一个 VectorIndex，白白多加载一份约 470MB 的模型权重。
    """
    result: dict = {"ok": True, "mode": config.RAG_MODE}

    if config.RAG_MODE == "bm25":
        result["skipped"] = "bm25 模式不使用语言配额"
        return result

    if retriever is None:
        # 延迟导入：service 反向依赖 retrieval，模块级导入会成环
        from modules.knowledge.service import get_retriever

        retriever = get_retriever()
    index = retriever._get_vector()
    if index is None:
        result.update(ok=False, skipped="向量索引不可用")
        print("[RAG] 门控自检跳过：向量索引不可用", file=sys.stderr)
        return result
    try:
        index.ensure()
    except Exception as exc:  # noqa: BLE001 - 自检失败不该挡住启动
        result.update(ok=False, skipped=f"向量模型加载失败：{exc}")
        print(f"[RAG] 门控自检跳过：向量模型加载失败 {exc}", file=sys.stderr)
        return result

    gate = config.RAG_LANG_GATE
    first = retriever.chunks[0] if retriever.chunks else None
    related_probe = f"{first.title} {first.section}" if first else "青光眼 随访 视野"

    def best_cosine(text: str) -> float:
        vec = index._encode([f"query: {text}"])[0]
        return float((index._matrix @ vec).max())

    related_best = best_cosine(related_probe)
    irrelevant_best = best_cosine(_IRRELEVANT_PROBE)
    # 两条探针里离 gate 最近的那一侧，就是门控最脆弱的方向
    headroom = round(min(gate - irrelevant_best, related_best - gate), 3)
    # 余量够不够不能用一个固定绝对值衡量：探针本身的间隔就只有 0.03 上下时，
    # 要求 0.05 余量等于永远判不过。所以取「绝对下限」与「间隔 1/4」中更宽松的那个
    # ——即 gate 只要落在两簇中间那一半区间里就算合格。
    spread = max(related_best - irrelevant_best, 0.0)
    tol = round(min(margin, spread / 4), 3)
    result.update(
        related_best=round(related_best, 3),
        irrelevant_best=round(irrelevant_best, 3),
        gate=gate,
        headroom=headroom,
        tol=tol,
        langs=sorted({c.lang for c in retriever.chunks if c.lang}),
    )

    if related_best <= gate:
        suggested = (
            round((related_best + irrelevant_best) / 2, 3)
            if related_best > irrelevant_best
            else None
        )
        result.update(ok=False, suggested_gate=suggested)
        print(
            f"[RAG] 门控失配：相关探针只有 {related_best:.3f} ≤ gate {gate}，"
            f"跨语言配额永远不会触发（英文块进不来）。"
            + (f" 建议 RAG_LANG_GATE={suggested}" if suggested else ""),
            file=sys.stderr,
        )
        return result

    if irrelevant_best >= gate:
        suggested = round((related_best + irrelevant_best) / 2, 3)
        result.update(ok=False, suggested_gate=suggested)
        print(
            f"[RAG] 门控失配：无关探针高达 {irrelevant_best:.3f} ≥ gate {gate}，"
            f"无关查询也会被塞进跨语言内容。建议 RAG_LANG_GATE={suggested}",
            file=sys.stderr,
        )
        return result

    if headroom < tol:
        result["thin"] = True
        print(
            f"[RAG] 门控余量偏小：无关 {irrelevant_best:.3f} / gate {gate} / 相关 {related_best:.3f}，"
            f"最窄一侧只有 {headroom:.3f}（这里要求 ≥{tol}）。暂时可用，"
            f"但语料或模型一变就可能翻车，建议重标：RAG_LANG_GATE≈{round((related_best + irrelevant_best) / 2, 3)}",
            file=sys.stderr,
        )
        return result

    print(
        f"[RAG] 门控自检通过：无关 {irrelevant_best:.3f} < gate {gate} < 相关 {related_best:.3f}"
        f"（余量 {headroom:.3f} ≥ {tol}）",
        file=sys.stderr,
    )
    return result
