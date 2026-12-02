"""Second-layer research results. Nothing here is linked into the patient Agent."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import isfinite

from modules.files.service import fundus_research_photo

TASK = "moderate_or_higher_dr"
TASK_VERSION = "flair-dr-logit-margin-v1"


class UnreadablePhoto(ValueError):
    """A photo could not be used for this research task."""


@dataclass(frozen=True)
class ResearchResult:
    sample_id: str
    status: str
    reason: str | None = None
    score: float | None = None
    signal: str | None = None
    task: str = TASK
    task_version: str = TASK_VERSION


def score_photos(
    samples: Sequence[tuple[str, bytes]],
    score_batch: Callable[[Sequence[bytes]], Sequence[float]],
    threshold: float | None = None,
) -> list[ResearchResult]:
    if threshold is not None and not isfinite(threshold):
        raise ValueError("研究阈值必须为有限值")
    if not samples:
        return []
    try:
        scores = list(score_batch([photo for _, photo in samples]))
        if len(scores) != len(samples):
            raise ValueError("模型输出数量和输入不一致")
    except UnreadablePhoto:
        if len(samples) > 1:
            # Recover valid rows when a batch contains an unreadable image.
            return [score_photos([sample], score_batch, threshold)[0] for sample in samples]
        return [ResearchResult(samples[0][0], "ungradable", "unreadable_image")]
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        reason = {
            FileNotFoundError: "model_asset_missing",
            TimeoutError: "inference_timeout",
            ModuleNotFoundError: "model_dependency_missing",
            ImportError: "model_dependency_missing",
        }.get(type(error), "inference_failed")
        return [ResearchResult(sample_id, "failed", reason) for sample_id, _ in samples]

    results = []
    for (sample_id, _), score in zip(samples, scores, strict=True):
        if not isinstance(score, (int, float)) or isinstance(score, bool) or not isfinite(score):
            results.append(ResearchResult(sample_id, "failed", "non_finite_score"))
            continue
        signal = None
        if threshold is not None:
            signal = "meets_threshold" if score >= threshold else "below_threshold"
        results.append(ResearchResult(sample_id, "completed", score=float(score), signal=signal))
    return results


def check_attachment(
    user_id: str, session_id: str, attachment_id: str,
    score_batch: Callable[[Sequence[bytes]], Sequence[float]],
    *, threshold: float | None = None, missing_required_field: bool = False,
    reviewed_at: float | None = None,
) -> ResearchResult:
    photo = fundus_research_photo(user_id, session_id, attachment_id, reviewed_at=reviewed_at)
    if photo is None:
        return ResearchResult(attachment_id, "not_eligible", "first_layer_not_approved")
    if missing_required_field:
        return ResearchResult(attachment_id, "ungradable", "required_field_missing")
    return score_photos([(attachment_id, photo)], score_batch, threshold)[0]
