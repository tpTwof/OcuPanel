"""Paired research evaluation on a patient-separated manifest."""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby
from math import ceil, isfinite
from random import Random

from .service import TASK


@dataclass(frozen=True)
class Sample:
    sample_id: str
    patient_id: str | None
    split: str
    image_sha256: str
    grade: int
    quality: str
    path: str = ""
    missing_required_field: bool = False
    device: str = ""
    site: str = ""
    duplicate_group: str = ""


def validate_manifest(samples: Iterable[Sample], *, image_only: bool = False) -> dict[str, Sample]:
    by_id: dict[str, Sample] = {}
    patient_splits: dict[str, str] = {}
    duplicate_splits: dict[str, str] = {}
    digests: set[str] = set()
    splits = {"test"} if image_only else {"development", "validation", "test"}
    qualities = {"good", "usable", "unknown"} if image_only else {"good", "usable"}
    for sample in samples:
        if (not sample.sample_id or sample.sample_id in by_id
                or (not sample.patient_id and not (image_only and sample.patient_id is None))):
            raise ValueError("样本 ID 重复或标识缺失")
        if (sample.split not in splits or sample.quality not in qualities
                or type(sample.grade) is not int or not 0 <= sample.grade <= 4
                or not isinstance(sample.missing_required_field, bool)
                or not re.fullmatch(r"[0-9a-f]{64}", sample.image_sha256)):
            raise ValueError("样本分组、画质、分级或 SHA-256 无效")
        if sample.patient_id and patient_splits.setdefault(sample.patient_id, sample.split) != sample.split:
            raise ValueError("同一患者跨数据集分组")
        if sample.duplicate_group and duplicate_splits.setdefault(
            sample.duplicate_group, sample.split,
        ) != sample.split:
            raise ValueError("近重复照片跨数据集分组")
        if sample.image_sha256 in digests:
            raise ValueError("重复原图")
        digests.add(sample.image_sha256)
        by_id[sample.sample_id] = sample
    if not by_id:
        raise ValueError("数据清单为空")
    return by_id


def _ranking(scored: list[tuple[float, bool]]) -> tuple[float | None, float | None]:
    positives = sum(label for _, label in scored)
    negatives = len(scored) - positives
    true_positive = false_positive = 0
    area_roc = area_pr = 0.0
    for _, group in groupby(sorted(scored, reverse=True), key=lambda item: item[0]):
        labels = [label for _, label in group]
        tp = sum(labels)
        fp = len(labels) - tp
        area_roc += fp * (true_positive + tp / 2)
        true_positive += tp
        false_positive += fp
        area_pr += tp * true_positive / (true_positive + false_positive)
    return (area_roc / (positives * negatives) if positives and negatives else None,
            area_pr / positives if positives else None)


def _intervals(rows: list[tuple[Sample, dict]], threshold: float) -> list[list[float] | None]:
    if any(sample.patient_id is None for sample, _ in rows):
        return [None, None]
    by_patient: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    for sample, result in rows:
        if sample.patient_id is not None and result["status"] == "completed":
            by_patient[sample.patient_id].append((sample.grade >= 2, result["score"] >= threshold))
    patients = list(by_patient.values())
    if len(patients) < 2:
        return [None, None]
    draws: tuple[list[float], list[float]] = ([], [])
    rng = Random(20261202)
    for _ in range(500):
        counts = [[0, 0], [0, 0]]
        for patient in rng.choices(patients, k=len(patients)):
            for truth, predicted in patient:
                counts[truth][predicted == truth] += 1
        for index, truth in enumerate((True, False)):
            incorrect, correct = counts[truth]
            if incorrect + correct:
                draws[index].append(correct / (incorrect + correct))
    bounds = []
    for values in draws:
        values.sort()
        bounds.append([values[int((len(values) - 1) * q)] for q in (0.025, 0.975)] if values else None)
    return bounds


def _metrics(rows: list[tuple[Sample, dict]], threshold: float) -> dict:
    scored = [(result["score"], sample.grade >= 2) for sample, result in rows
              if result["status"] == "completed"]
    tp = sum(score >= threshold and truth for score, truth in scored)
    fp = sum(score >= threshold and not truth for score, truth in scored)
    positive_scored = sum(truth for _, truth in scored)
    negative_scored = len(scored) - positive_scored
    auc, ap = _ranking(scored)
    sensitivity_ci, specificity_ci = _intervals(rows, threshold)
    patient_ids = {sample.patient_id for sample, _ in rows}
    return {
        "samples": len(rows), "patients": None if None in patient_ids else len(patient_ids),
        "positives": sum(sample.grade >= 2 for sample, _ in rows),
        "scored": len(scored), "positive_scored": positive_scored, "negative_scored": negative_scored,
        "tp": tp, "fp": fp, "fn": positive_scored - tp, "tn": negative_scored - fp,
        "coverage": len(scored) / len(rows),
        "ungradable_rate": sum(row["status"] == "ungradable" for _, row in rows) / len(rows),
        "failure_rate": sum(row["status"] == "failed" for _, row in rows) / len(rows),
        "sensitivity": tp / positive_scored if positive_scored else None,
        "specificity": 1 - fp / negative_scored if negative_scored else None,
        "sensitivity_ci95": sensitivity_ci, "specificity_ci95": specificity_ci,
        "auroc": auc, "auprc_average_precision": ap,
    }


def _matched_predictions(samples: dict[str, Sample], predictions: Iterable[dict], split: str) -> tuple[
    list[tuple[Sample, dict]], str,
]:
    selected = {key: sample for key, sample in samples.items() if sample.split == split}
    rows = {}
    for result in predictions:
        sample_id = result["sample_id"]
        if (sample_id not in selected or sample_id in rows or result.get("task") != TASK
                or result.get("image_sha256") != selected[sample_id].image_sha256):
            raise ValueError("模型结果与评价清单的图像或任务不一致")
        score, status = result.get("score"), result["status"]
        if status == "completed":
            if not isinstance(score, (float, int)) or isinstance(score, bool) or not isfinite(score):
                raise ValueError("完成结果缺少有限分数")
        elif status not in {"failed", "ungradable"} or score is not None:
            raise ValueError("模型结果状态无效")
        rows[sample_id] = result
    if not selected or rows.keys() != selected.keys():
        raise ValueError("模型结果未覆盖评价分组")
    versions = {result.get("model_version") for result in rows.values()}
    if len(versions) != 1 or not all(isinstance(version, str) and version for version in versions):
        raise ValueError("评价必须使用同一可追溯的模型版本")

    return [(sample, rows[sample_id]) for sample_id, sample in selected.items()], next(iter(versions))


def calibrate(samples: dict[str, Sample], predictions: Iterable[dict], *,
              target_sensitivity: float) -> dict:
    """Select the highest threshold meeting the prespecified validation sensitivity."""
    if not isfinite(target_sensitivity) or not 0 < target_sensitivity <= 1:
        raise ValueError("目标敏感度须大于 0 且不超过 1")
    pairs, version = _matched_predictions(samples, predictions, "validation")
    positive_scores = sorted(
        (result["score"] for sample, result in pairs if sample.grade >= 2 and result["status"] == "completed"),
        reverse=True,
    )
    if not positive_scores or not any(
        sample.grade < 2 and result["status"] == "completed" for sample, result in pairs
    ):
        raise ValueError("阈值验证至少需要得到分数的阳性和阴性样本")
    threshold = positive_scores[ceil(Decimal(str(target_sensitivity)) * len(positive_scores)) - 1]
    return {
        "task": TASK, "model_version": version, "split": "validation", "threshold": threshold,
        "target_sensitivity": target_sensitivity, "overall": _metrics(pairs, threshold),
    }


def evaluate(samples: dict[str, Sample], predictions: Iterable[dict], *, split: str,
             threshold: float) -> dict:
    if not isfinite(threshold):
        raise ValueError("评价阈值必须为有限值")
    pairs, version = _matched_predictions(samples, predictions, split)
    groups: dict[str, list[tuple[Sample, dict]]] = defaultdict(list)
    for pair in pairs:
        sample = pair[0]
        for key in ("quality", "device", "site"):
            value = getattr(sample, key)
            if value:
                groups[f"{key}:{value}"].append(pair)
    return {"task": TASK, "model_version": version, "split": split,
            "threshold": threshold, "overall": _metrics(pairs, threshold),
            "groups": {key: _metrics(group, threshold) for key, group in groups.items()}}
