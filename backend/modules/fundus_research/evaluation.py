"""Paired research evaluation on a patient-separated manifest across all fundus tasks."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby
from math import ceil, isfinite
from random import Random

from . import amd, glaucoma, pathologic_myopia, retinitis_pigmentosa
from .service import TASK

SUPPORTED_TASKS = frozenset({
    TASK,
    glaucoma.TASK,
    amd.TASK,
    pathologic_myopia.TASK,
    retinitis_pigmentosa.TASK,
})


@dataclass(frozen=True)
class Sample:
    sample_id: str
    patient_id: str | None
    split: str
    image_sha256: str
    grade: int | None = None
    quality: str = "good"
    path: str = ""
    missing_required_field: bool = False
    device: str = ""
    site: str = ""
    duplicate_group: str = ""
    task: str = TASK
    label: bool | int | None = None
    eye: str = ""


def is_positive(sample: Sample) -> bool:
    """Resolve binary target reference for a sample: explicit label overrides DR 0-4 grade."""
    if sample.label is not None:
        return bool(sample.label)
    if sample.grade is not None:
        return sample.grade >= 2
    raise ValueError(f"样本 {sample.sample_id} 缺少参考标签")


def validate_manifest(samples: Iterable[Sample], *, image_only: bool = False,
                      expected_task: str | None = None) -> dict[str, Sample]:
    by_id: dict[str, Sample] = {}
    patient_splits: dict[str, str] = {}
    duplicate_splits: dict[str, str] = {}
    digests_by_task: dict[str, set[str]] = defaultdict(set)
    splits = {"test"} if image_only else {"development", "validation", "test"}
    qualities = {"good", "usable", "unknown"} if image_only else {"good", "usable"}
    for sample in samples:
        if (not sample.sample_id or sample.sample_id in by_id
                or (not sample.patient_id and not (image_only and sample.patient_id is None))):
            raise ValueError("样本 ID 重复或标识缺失")
        if sample.task not in SUPPORTED_TASKS:
            raise ValueError(f"未知评估任务: {sample.task}")
        if expected_task is not None and sample.task != expected_task:
            raise ValueError("样本清单包含与当前任务不一致的记录")
        valid_grade = sample.grade is None or (type(sample.grade) is int and 0 <= sample.grade <= 4)
        valid_label = sample.label is None or (
            isinstance(sample.label, bool) or (type(sample.label) is int and sample.label in {0, 1})
        )
        has_reference = (sample.grade is not None if sample.task == TASK and sample.label is None
                         else sample.label is not None or sample.grade is not None)
        if not valid_grade or not valid_label or not has_reference:
            raise ValueError("样本参考分级或二元标签无效")
        if sample.eye and sample.eye not in {"OD", "OS", "left", "right", "L", "R"}:
            raise ValueError("眼别标识无效")
        if (sample.split not in splits or sample.quality not in qualities
                or not isinstance(sample.missing_required_field, bool)
                or not re.fullmatch(r"[0-9a-f]{64}", sample.image_sha256)):
            raise ValueError("样本分组、画质、分级或 SHA-256 无效")
        if sample.patient_id and patient_splits.setdefault(sample.patient_id, sample.split) != sample.split:
            raise ValueError("同一患者跨数据集分组")
        if sample.duplicate_group and duplicate_splits.setdefault(
            sample.duplicate_group, sample.split,
        ) != sample.split:
            raise ValueError("近重复照片跨数据集分组")
        if sample.image_sha256 in digests_by_task[sample.task]:
            raise ValueError("重复原图")
        digests_by_task[sample.task].add(sample.image_sha256)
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


def _intervals(rows: list[tuple[Sample, dict]], threshold: float) -> tuple[
    list[float] | None, list[float] | None, list[float] | None,
]:
    if any(sample.patient_id is None for sample, _ in rows):
        return None, None, None
    by_patient: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    for sample, result in rows:
        if sample.patient_id is not None and result["status"] == "completed":
            by_patient[sample.patient_id].append((is_positive(sample), float(result["score"])))
    patients = list(by_patient.values())
    if len(patients) < 2:
        return None, None, None
    sens_draws: list[float] = []
    spec_draws: list[float] = []
    auc_draws: list[float] = []
    rng = Random(20261202)
    for _ in range(500):
        counts = [[0, 0], [0, 0]]
        drawn_scores: list[tuple[float, bool]] = []
        for patient in rng.choices(patients, k=len(patients)):
            for truth, score in patient:
                predicted = score >= threshold
                counts[truth][predicted == truth] += 1
                drawn_scores.append((score, truth))
        for index, truth in enumerate((True, False)):
            incorrect, correct = counts[truth]
            if incorrect + correct:
                (sens_draws if index == 0 else spec_draws).append(correct / (incorrect + correct))
        auc_val, _ = _ranking(drawn_scores)
        if auc_val is not None:
            auc_draws.append(auc_val)

    def percentile_ci(values: list[float]) -> list[float] | None:
        if not values:
            return None
        values.sort()
        return [values[int((len(values) - 1) * q)] for q in (0.025, 0.975)]

    return percentile_ci(sens_draws), percentile_ci(spec_draws), percentile_ci(auc_draws)


def three_way_outcomes(rows: list[tuple[Sample, dict]], low: float | None, high: float) -> dict:
    """Evaluate reject-option / dual-threshold outcomes (flag >= high, below < low, defer otherwise)."""
    if low is not None and low > high:
        raise ValueError("下界阈值不能高于上界阈值")
    counts: Counter[str] = Counter()
    scored_total = 0
    for sample, result in rows:
        if result["status"] != "completed":
            continue
        scored_total += 1
        score = float(result["score"])
        truth = "target" if is_positive(sample) else "other"
        decision = "flag" if score >= high else "below" if low is not None and score < low else "defer"
        counts[f"{truth}_{decision}"] += 1
    conclusive = counts["target_flag"] + counts["target_below"] + counts["other_flag"] + counts["other_below"]
    return {
        **{f"{truth}_{decision}": counts[f"{truth}_{decision}"]
           for truth in ("target", "other") for decision in ("flag", "below", "defer")},
        "scored": scored_total,
        "conclusive": conclusive,
        "conclusive_rate": conclusive / scored_total if scored_total else None,
    }


def _metrics(rows: list[tuple[Sample, dict]], threshold: float, *,
             low_threshold: float | None = None) -> dict:
    scored = [(float(result["score"]), is_positive(sample)) for sample, result in rows
              if result["status"] == "completed"]
    tp = sum(score >= threshold and truth for score, truth in scored)
    fp = sum(score >= threshold and not truth for score, truth in scored)
    positive_scored = sum(truth for _, truth in scored)
    negative_scored = len(scored) - positive_scored
    auc, ap = _ranking(scored)
    sensitivity_ci, specificity_ci, auroc_ci = _intervals(rows, threshold)
    patient_ids = {sample.patient_id for sample, _ in rows}
    metrics = {
        "samples": len(rows), "patients": None if None in patient_ids else len(patient_ids),
        "positives": sum(is_positive(sample) for sample, _ in rows),
        "scored": len(scored), "positive_scored": positive_scored, "negative_scored": negative_scored,
        "tp": tp, "fp": fp, "fn": positive_scored - tp, "tn": negative_scored - fp,
        "coverage": len(scored) / len(rows),
        "ungradable_rate": sum(row["status"] == "ungradable" for _, row in rows) / len(rows),
        "failure_rate": sum(row["status"] == "failed" for _, row in rows) / len(rows),
        "sensitivity": tp / positive_scored if positive_scored else None,
        "specificity": 1 - fp / negative_scored if negative_scored else None,
        "sensitivity_ci95": sensitivity_ci, "specificity_ci95": specificity_ci,
        "auroc": auc, "auroc_ci95": auroc_ci, "auprc_average_precision": ap,
    }
    if low_threshold is not None:
        metrics["reject_option"] = three_way_outcomes(rows, low_threshold, threshold)
    return metrics


def _matched_predictions(samples: dict[str, Sample], predictions: Iterable[dict], split: str, *,
                         task: str | None = None) -> tuple[list[tuple[Sample, dict]], str, str]:
    selected = {
        key: sample for key, sample in samples.items()
        if sample.split == split and (task is None or sample.task == task)
    }
    if not selected:
        raise ValueError("模型结果未覆盖评价分组")
    tasks_in_manifest = {sample.task for sample in selected.values()}
    if len(tasks_in_manifest) != 1:
        raise ValueError("单次评估只能包含同一任务")
    active_task = next(iter(tasks_in_manifest))
    rows = {}
    for result in predictions:
        sample_id = result["sample_id"]
        if (sample_id not in selected or sample_id in rows or result.get("task") != active_task
                or result.get("image_sha256") != selected[sample_id].image_sha256):
            raise ValueError("模型结果与评价清单的图像或任务不一致")
        score, status = result.get("score"), result["status"]
        if status == "completed":
            if not isinstance(score, (float, int)) or isinstance(score, bool) or not isfinite(score):
                raise ValueError("完成结果缺少有限分数")
        elif status not in {"failed", "ungradable"} or score is not None:
            raise ValueError("模型结果状态无效")
        rows[sample_id] = result
    if rows.keys() != selected.keys():
        raise ValueError("模型结果未覆盖评价分组")
    versions = {result.get("model_version") for result in rows.values()}
    if len(versions) != 1 or not all(isinstance(version, str) and version for version in versions):
        raise ValueError("评价必须使用同一可追溯的模型版本")

    return [(sample, rows[sample_id]) for sample_id, sample in selected.items()], next(iter(versions)), active_task


def calibrate(samples: dict[str, Sample], predictions: Iterable[dict], *,
              target_sensitivity: float, task: str | None = None) -> dict:
    """Select the highest threshold meeting the prespecified validation sensitivity."""
    if not isfinite(target_sensitivity) or not 0 < target_sensitivity <= 1:
        raise ValueError("目标敏感度须大于 0 且不超过 1")
    pairs, version, active_task = _matched_predictions(samples, predictions, "validation", task=task)
    positive_scores = sorted(
        (float(result["score"]) for sample, result in pairs
         if is_positive(sample) and result["status"] == "completed"),
        reverse=True,
    )
    if not positive_scores or not any(
        not is_positive(sample) and result["status"] == "completed" for sample, result in pairs
    ):
        raise ValueError("阈值验证至少需要得到分数的阳性和阴性样本")
    threshold = positive_scores[ceil(Decimal(str(target_sensitivity)) * len(positive_scores)) - 1]
    return {
        "task": active_task, "model_version": version, "split": "validation", "threshold": threshold,
        "target_sensitivity": target_sensitivity, "overall": _metrics(pairs, threshold),
    }


def evaluate(samples: dict[str, Sample], predictions: Iterable[dict], *, split: str,
             threshold: float, low_threshold: float | None = None, task: str | None = None) -> dict:
    if not isfinite(threshold):
        raise ValueError("评价阈值必须为有限值")
    if low_threshold is not None and not isfinite(low_threshold):
        raise ValueError("评价下界阈值必须为有限值")
    pairs, version, active_task = _matched_predictions(samples, predictions, split, task=task)
    groups: dict[str, list[tuple[Sample, dict]]] = defaultdict(list)
    for pair in pairs:
        sample = pair[0]
        for key in ("quality", "device", "site", "eye"):
            value = getattr(sample, key)
            if value:
                groups[f"{key}:{value}"].append(pair)
    report = {
        "task": active_task, "model_version": version, "split": split,
        "threshold": threshold,
        "overall": _metrics(pairs, threshold, low_threshold=low_threshold),
        "groups": {key: _metrics(group, threshold, low_threshold=low_threshold) for key, group in groups.items()},
    }
    if low_threshold is not None:
        report["low_threshold"] = low_threshold
    return report


def evaluate_multi_task_false_alarm(
    samples_by_task: dict[str, dict[str, Sample]],
    predictions_by_task: dict[str, Iterable[dict]],
    thresholds_by_task: dict[str, float],
    *,
    split: str = "test",
) -> dict:
    """Compute per-image / per-visit rate of 'at least one false positive flag across evaluated tasks'."""
    if not thresholds_by_task:
        raise ValueError("至少需要一个任务的评价阈值")
    image_flags: dict[str, dict[str, bool]] = defaultdict(lambda: {"any_false_alarm": False, "all_negative": True})
    per_task = {}
    for task, threshold in thresholds_by_task.items():
        manifest = samples_by_task[task]
        pairs, _, _ = _matched_predictions(manifest, predictions_by_task[task], split, task=task)
        per_task[task] = _metrics(pairs, threshold)
        for sample, result in pairs:
            if result["status"] != "completed":
                continue
            truth = is_positive(sample)
            flagged = float(result["score"]) >= threshold
            entry = image_flags[sample.image_sha256]
            if truth:
                entry["all_negative"] = False
            elif flagged:
                entry["any_false_alarm"] = True
    total_images = len(image_flags)
    any_fp = sum(1 for item in image_flags.values() if item["any_false_alarm"])
    clean_negatives = [item for item in image_flags.values() if item["all_negative"]]
    any_fp_among_all_negative = sum(1 for item in clean_negatives if item["any_false_alarm"])
    return {
        "split": split,
        "evaluated_images": total_images,
        "images_with_any_false_alarm": any_fp,
        "any_false_alarm_rate": any_fp / total_images if total_images else None,
        "all_negative_images": len(clean_negatives),
        "false_alarm_rate_among_all_negative": (
            any_fp_among_all_negative / len(clean_negatives) if clean_negatives else None
        ),
        "tasks": per_task,
    }
