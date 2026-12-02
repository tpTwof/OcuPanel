"""Accept patient-education evidence against the question supplied by the user."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from functools import lru_cache
from threading import Lock
from time import perf_counter
from unicodedata import normalize

from core import config
from modules.knowledge.corpus import load_guideline
from modules.knowledge.paths import CORPUS_DIR
from modules.knowledge.retrieval import _tokenize
from modules.knowledge.service import _patient_retriever, retrieve_patient_education

logger = logging.getLogger(__name__)

ORIGINAL_LIMIT = 8
CANDIDATE_LIMIT = 12
EVIDENCE_LIMIT = 3

_OVERVIEW = re.compile(
    r"(?:我(?:想|希望)?|想|希望|请)?(?:了解|浏览|看看|学习|介绍)?(?:一下|一些)?"
    r"(?:眼科|眼健康|护眼)(?:科普|知识|相关的东西|相关内容|相关知识)?"
    r"(?:.{0,24}(?:科普主题|入门|从哪|先看))?", re.IGNORECASE,
)
_FOLLOW_UP = re.compile(r"(?:那|这个|那个|它|这两种|对此)(?:呢|是什么|是什么意思|有什么表现|怎么回事)?[？?]?")
_QUOTED = re.compile(r'[「『“‘"\']([^」』”’"\'\n]{2,60})[」』”’"\']')
_IDENTIFIER = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]{2,}[A-Za-z0-9]*-\d+|[A-Z]{2,8}\d*)(?![A-Za-z0-9])")
_TERM_QUESTION = re.compile(
    r"(?:^|[，,。；;：:]|想查|核实|查询|了解|解释|科普)\s*([^，,。；;：:？?]{2,22}?)\s*"
    r"(?:是什么意思|是什么|有没有(?:可靠)?出处|是否有出处|有(?:什么|哪些)常见表现)"
)
_CONTEXT_TOKENS = frozenset({
    "眼科", "眼底", "眼健", "健康", "科普", "体征", "症状", "表现", "常见", "原因", "资料",
    "眼睛", "想了", "了解", "检查", "相关", "什么", "哪些", "出处", "the", "and", "eye",
    "eyes", "vision", "symptoms", "signs", "conditions", "about", "with", "from", "that",
})
_THEMES = ("常见眼部症状", "看屏幕与眼部不适", "看近处和远处时的视力变化")
_ASPECTS = {
    "symptoms": re.compile(r"症状|表现|symptoms"),
    "causes": re.compile(r"病因|原因|为什么|有什么关系|有何关系|causes?|\bwhy\b"),
}


def _normalized(text: str) -> str:
    return " ".join(normalize("NFKC", text).casefold().split())


def _contains(text: str, term: str) -> bool:
    if term.isascii():
        return bool(re.search(rf"(?<![a-z0-9-]){re.escape(term)}(?![a-z0-9-])", text))
    return term in text


@lru_cache(maxsize=1)
def _concepts() -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]]]:
    """Resolve aliases from the source concepts explicitly anchored to patient clauses."""
    eligible = {chunk.id for chunk in _patient_retriever().chunks}
    aliases: dict[str, set[str]] = defaultdict(set)
    anchors: dict[str, set[str]] = defaultdict(set)
    for path in sorted((CORPUS_DIR / "guidelines").glob("*.json")):
        try:
            data = load_guideline(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue  # The corpus loader reports and excludes these sources.
        for row in data["evidence"]:
            if row["id"] not in eligible:
                continue
            for anchor in row.get("anchors", []):
                concept = data["concepts"].get(anchor)
                if concept:
                    aliases[anchor].update(_normalized(value) for value in [concept["label"], *concept.get("aliases", [])]
                                           if len(value.strip()) >= 2)
                    anchors[row["id"]].add(anchor)
    return ({key: frozenset(value) for key, value in aliases.items()},
            {key: frozenset(value) for key, value in anchors.items()})


def _question_shape(original: str) -> tuple[bool, str]:
    parts = re.split(r"[，,。！!?？；;]", original, maxsplit=1)
    head = parts[0].replace(" ", "")
    browse = bool(_OVERVIEW.fullmatch(head))
    if not browse:
        return False, original
    detail = parts[1].strip(" ？?。！!") if len(parts) > 1 else ""
    if not detail or re.fullmatch(r"(?:有)?(?:哪些|什么)(?:科普)?(?:主题|方向).{0,12}", detail):
        return True, ""
    return True, detail


class _QuestionEvidence:
    def __init__(self, question: str):
        self.question = _normalized(question)
        self.aliases, self.anchors = _concepts()
        self.concepts = frozenset(key for key, values in self.aliases.items()
                                  if any(_contains(self.question, alias) for alias in values))
        hard_terms = {_normalized(term) for term in _QUOTED.findall(question) + _IDENTIFIER.findall(question)}
        if not hard_terms and not self.concepts:
            hard_terms.update(_normalized(term.strip("的 ")) for term in _TERM_QUESTION.findall(question))
        self.terms = frozenset(term for term in hard_terms if term and term not in _CONTEXT_TOKENS
                               and all(term not in self.aliases[key] for key in self.concepts))
        self.aspects = frozenset(key for key, pattern in _ASPECTS.items() if pattern.search(self.question))
        self.required = frozenset(("term", term) for term in self.terms) | frozenset(
            ("concept", key) for key in self.concepts
        ) | frozenset(("aspect", key) for key in self.aspects)
        self.words = set(_tokenize(self.question)) - _CONTEXT_TOKENS

    def covers(self, candidate: dict) -> frozenset[tuple[str, str]]:
        text = _normalized(" ".join(candidate.get(field) or "" for field in ("title", "section", "text")))
        backed_concepts = self.concepts & self.anchors.get(candidate["id"], frozenset())
        coverage = {("concept", key) for key in backed_concepts}
        coverage.update(("term", term) for term in self.terms if _contains(text, term))
        if not self.terms and not self.concepts and len(self.words & set(_tokenize(text))) >= 2:
            # Independent overlap with the original question also works for an expanded candidate.
            coverage.add(("symptom", "word_overlap"))
        section = _normalized(candidate.get("section") or "")
        facets = {key for key in self.aspects if _ASPECTS[key].search(section)}
        if not coverage or (self.aspects and not facets):
            return frozenset()
        coverage.update(("aspect", key) for key in facets)
        return frozenset(coverage)


class PatientEvidenceSearch:
    """One user turn owns the original question, evidence budget, and expansion decision."""

    def __init__(self, original_query: str, *, referenced_question: str = ""):
        self.original_query = original_query
        self.browse, self.question = _question_shape(original_query)
        self.original_lookup = original_query
        if _FOLLOW_UP.fullmatch(self.question.strip()):
            self.question = referenced_question.strip()
            self.original_lookup = f"{original_query} {self.question}"
        self.lock = Lock()
        self.verifier: _QuestionEvidence | None = None
        self.stages: list[str] = []
        self.seen: set[str] = set()
        self.accepted: list[tuple[dict, frozenset[tuple[str, str]]]] = []

    def _search(self, query: str, stage: str, limit: int) -> None:
        assert self.verifier is not None
        started = perf_counter()
        candidates = retrieve_patient_education(query, limit=limit + len(self.seen), raise_on_error=True)
        self.stages.append(stage)
        rejected = duplicates = count = 0
        accepted_ids = []
        for candidate in candidates:
            if candidate["id"] in self.seen:
                duplicates += 1
                continue
            if count >= limit:
                break
            count += 1
            self.seen.add(candidate["id"])
            coverage = self.verifier.covers(candidate)
            if not coverage or not candidate.get("url"):
                rejected += 1
                continue
            evidence = {key: candidate[key] for key in ("id", "title", "url", "section", "text") if key in candidate}
            evidence["stage"] = stage
            accepted_ids.append(candidate["id"])
            self.accepted.append((evidence, coverage))
        logger.info("patient_query_evidence stage=%s candidates=%d rejected_coverage_or_source=%d duplicates=%d "
                    "accepted_ids=%s elapsed_ms=%.1f", stage, count, rejected, duplicates,
                    ",".join(accepted_ids) or "-", (perf_counter() - started) * 1000)

    def _final_evidence(self) -> tuple[list[dict], bool]:
        assert self.verifier is not None
        remaining = list(self.accepted)
        covered: set[tuple[str, str]] = set()
        evidence = []
        while remaining and len(evidence) < EVIDENCE_LIMIT:
            best = max(range(len(remaining)), key=lambda idx: len(remaining[idx][1] - covered))
            entry, coverage = remaining.pop(best)
            covered.update(coverage)
            evidence.append(entry)
        return evidence, bool(evidence) and self.verifier.required.issubset(covered)

    def lookup(self, expanded_query: str = "") -> dict:
        with self.lock:
            topics = list(_THEMES) if self.browse else []
            if not self.question or not config.RAG_ENABLED:
                state = "overview" if self.browse and not self.question else (
                    "clarify" if not self.question else "unavailable"
                )
                return {"status": state, "topics": topics, "evidence": [], "stages": [], "evaluated": 0}
            if self.verifier is None:
                self.verifier = _QuestionEvidence(self.question)
            if not self.stages:
                self._search(self.original_lookup, "original", ORIGINAL_LIMIT)
            evidence, enough = self._final_evidence()
            can_expand = not enough and "expanded" not in self.stages
            if can_expand and expanded_query.strip() and _normalized(expanded_query) != _normalized(self.original_query):
                self._search(expanded_query, "expanded", CANDIDATE_LIMIT - len(self.seen))
                evidence, enough = self._final_evidence()
                can_expand = False
            return {"status": "found" if enough else "partial" if evidence else "no_match", "topics": topics,
                    "evidence": evidence, "needs_expansion": can_expand, "stages": list(self.stages),
                    "evaluated": len(self.seen)}
