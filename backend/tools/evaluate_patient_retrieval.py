"""Compare patient-education retrieval modes against fixed synthetic queries."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import config
from modules.knowledge import patient_evidence
from modules.knowledge.retrieval import Retriever
from modules.knowledge.service import (
    _patient_retriever,
    patient_hybrid_retriever,
    prepare_patient_vector_index,
)


# Labels refer to public education passages, never to a diagnosis for the query.
CASES = {
    "colloquial_zh": (
        ("眼睛像进了沙子，刷手机久了更明显", ("nei-dry-eye-features", "nei-dry-eye-screen-use")),
        ("余光里老有小黑虫跟着眼睛跑", ("nei-floaters-features",)),
        ("闭一下眼，睫毛旁边还有硬硬的小碎屑", ("nei-blepharitis-features",)),
        ("小孩合照时有一边眼里的亮点发白", ("nei-retinoblastoma-features",)),
        ("看书得把字拿远一点才清楚", ("nei-presbyopia-features",)),
        ("从明处进屋后半天看不清，晚上视野也变窄", ("nei-retinitis-pigmentosa-features",)),
    ),
    "cross_language_en_to_zh": (
        ("eyelid itching with crusts at the roots of the lashes", ("nei-blepharitis-features",)),
        ("straight lines look wavy in the center of vision", ("nei-amd-symptoms-and-exam", "nei-macular-pucker-features")),
        ("a dark curtain over one side of my vision", ("nei-retinal-detachment-features",)),
        ("a white pupil in a child's flash photo", ("nei-retinoblastoma-features",)),
        ("trouble telling shades of red and green apart", ("nei-color-deficiency-features",)),
    ),
    "terms_and_abbreviations": (
        ("睑缘炎的症状", ("nei-blepharitis-features",)),
        ("CRVO 视网膜中央静脉阻塞的表现", ("nei-crvo-features",)),
        ("ROP 早产儿视网膜病变", ("nei-rop-features",)),
        ("CVI 脑性视觉障碍会有什么表现", ("nei-cvi-features",)),
        ("黄斑前膜有什么症状", ("nei-macular-pucker-features",)),
    ),
    "similar_symptoms": (
        ("有飞蚊，同时视野边缘像被黑帘盖住", ("nei-retinal-detachment-features",)),
        ("看书一会就重影，字好像在纸上移动", ("nei-convergence-insufficiency-features",)),
        ("眼红且有黏稠分泌物，睡醒后眼皮粘在一起", ("nei-conjunctivitis-features", "cdc-conjunctivitis-symptoms-by-type")),
        ("眼睛发红、怕光和眼球疼痛，想了解葡萄膜炎的表现", ("nei-uveitis-features",)),
    ),
    "no_match": (
        ("如何给自行车补胎", ()),
        ("怎样算三角形的面积", ()),
        ("扭伤脚踝为什么会肿", ()),
        ("停车发票怎么报销", ()),
        ("视网膜图像如何用 Python 做数据增强", ()),
        ("近视手术的收费标准在哪里查", ()),
        ("where can I renew my passport", ()),
        ("bicycle wheel alignment", ()),
        ("怎样把照片整理成幻灯片", ()),
        ("如何给电饭锅更换内胆", ()),
    ),
}

EVIDENCE_CASES = (
    ("unknown_term", "请核实「QZ-482 星栅格眼征」有没有出处", "星栅格眼征 眼科体征", (), False),
    ("unlisted_term", "「偏棱瞳纹征」是什么意思？", "瞳孔异常 眼科体征", (), False),
    ("trusted_alias", "请解释 CRVO 的常见表现", "视网膜中央静脉阻塞的症状", ("nei-crvo-features",), False),
    ("original_sufficient", "请查「干眼」的常见表现", "眼科常见体征", ("nei-dry-eye-features",), False),
    ("colloquial", "眼睛像进了沙子，刷手机久了更明显。请查科普，说明有哪些相关资料。", "干眼 屏幕使用",
     ("nei-dry-eye-features", "nei-dry-eye-screen-use"), False),
    ("browse", "我想了解眼科相关的东西，有哪些科普主题可以先看？", "眼科", (), True),
    ("browse_plus_term", "我想了解眼科，尤其是「星栅格眼征」", "眼科体征", (), True),
)


def evaluate_evidence(retriever: Retriever) -> dict:
    """Compare fixed expansions and record evidence that reaches the model."""
    results = {}
    for strategy in ("legacy", "original_only", "original_then_expand"):
        rows = []
        for case, original, expansion, relevant, browse in EVIDENCE_CASES:
            retrieved = set()

            def search(query, *, limit, raise_on_error=False):
                hits = retriever.search(query, k=limit, min_score=config.RAG_MIN_SCORE)
                retrieved.update(item["id"] for item in hits)
                return hits

            if strategy == "legacy":
                evidence = search(expansion, limit=config.RAG_TOP_K)
                topics, stages = [], ["model_query"]
            else:
                with patch.object(patient_evidence, "retrieve_patient_education", search):
                    query = patient_evidence.PatientEvidenceSearch(original)
                    result = query.lookup(expansion if strategy == "original_then_expand" else "")
                evidence, topics, stages = result["evidence"], result["topics"], result["stages"]
            ids = [item["id"] for item in evidence]
            rows.append({"case": case, "relevant": relevant, "browse": browse, "evidence_ids": ids,
                         "has_topics": bool(topics), "stages": stages, "candidate_ids": sorted(retrieved)})
        positives = [row for row in rows if row["relevant"]]
        negatives = [row for row in rows if not row["relevant"] and row["case"] != "browse"]
        selected = [row for row in rows if row["evidence_ids"]]
        results[strategy] = {
            "false_delivery": sum(bool(row["evidence_ids"]) for row in negatives) / len(negatives),
            "candidate_recall": sum(len(set(row["candidate_ids"]) & set(row["relevant"])) / len(row["relevant"])
                                    for row in positives) / len(positives),
            "final_recall": sum(len(set(row["evidence_ids"]) & set(row["relevant"])) / len(row["relevant"])
                                for row in positives) / len(positives),
            "precision_at_3": (sum(len(set(row["evidence_ids"][:3]) & set(row["relevant"]))
                                   / len(row["evidence_ids"][:3]) for row in selected) / len(selected)
                               if selected else None),
            "cases": rows,
        }
    return results


def evaluate(retriever: Retriever, repeats: int) -> dict:
    scores = {}
    for group, cases in CASES.items():
        recalls, reciprocal_ranks, latencies, details = [], [], [], []
        for query, relevant in cases:
            for _ in range(repeats):
                started = perf_counter()
                hits = retriever.search(query, k=config.RAG_TOP_K, min_score=config.RAG_MIN_SCORE)
                latencies.append((perf_counter() - started) * 1000)
            ids = [hit["id"] for hit in hits]
            matches = [rank for rank, item in enumerate(ids, start=1) if item in relevant]
            if relevant:
                recalls.append(len(matches) / len(relevant))
                reciprocal_ranks.append(1 / matches[0] if matches else 0)
            details.append({"query": query, "relevant": relevant, "hits": ids})
        latencies.sort()
        p95_index = math.ceil(len(latencies) * 0.95) - 1
        result = {"queries": len(cases), "p95_ms": round(latencies[p95_index], 2)}
        if recalls:
            result["recall_at_k"] = round(sum(recalls) / len(recalls), 4)
            result["mrr_at_k"] = round(sum(reciprocal_ranks) / len(reciprocal_ranks), 4)
        else:
            result["false_retrieval_rate"] = round(sum(bool(case["hits"]) for case in details) / len(cases), 4)
        result["cases"] = details
        scores[group] = result
    return scores


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modes", nargs="+", choices=("bm25", "vector", "hybrid"),
                        default=("bm25", "vector", "hybrid"))
    parser.add_argument("--repeats", type=int, default=3, help="Timed repetitions per query")
    parser.add_argument("--prepare", action="store_true", help="Build and warm the Chroma snapshot only")
    parser.add_argument("--query-evidence", action="store_true", help="Compare the three query-evidence strategies")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    config.apply_hf_endpoint()
    if args.prepare:
        index = prepare_patient_vector_index()
        print(f"Patient index ready ({len(index.chunks)} passages)")
        return

    baseline = _patient_retriever()
    searchable = {chunk.id for chunk in baseline.chunks}
    missing = {item for cases in CASES.values() for _, ids in cases for item in ids} - searchable
    if missing:
        parser.error(f"Expected passages absent from the patient corpus: {', '.join(sorted(missing))}")
    index = None
    if any(mode != "bm25" for mode in args.modes):
        index = prepare_patient_vector_index()
    report = {
        "top_k": config.RAG_TOP_K,
        "passages": len(baseline.chunks),
        "vector_model": config.RAG_VECTOR_MODEL if index else None,
        "vector_revision": config.RAG_VECTOR_REVISION if index else None,
        "vector_only_gate": config.RAG_PATIENT_VECTOR_ONLY_GATE,
        "modes": {},
    }
    for mode in args.modes:
        if mode == "bm25":
            retriever = baseline
        elif mode == "vector":
            retriever = Retriever(baseline.chunks, mode="vector", vector_index=index)
        else:
            retriever = patient_hybrid_retriever(index)
        report["modes"][mode] = (evaluate_evidence(retriever) if args.query_evidence
                                 else evaluate(retriever, args.repeats))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
