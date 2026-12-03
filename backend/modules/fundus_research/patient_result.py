"""Format the same versioned eye-analysis result for chat and local queries."""

import logging
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from core import config

from . import glaucoma
from .flair import MODEL_REVISION, PREPROCESS_VERSION
from .linear_probe import PROBE_THRESHOLD, PROBE_VERSION
from .service import TASK, TASK_VERSION

VIEW_CHECK_VERSION = "fundus-required-views-v1"
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
View = Literal["macula", "optic_disc"]


def active_task_version() -> str:
    return PROBE_VERSION if config.FUNDUS_RESEARCH_LINEAR_PROBE else TASK_VERSION


class PatientRelease(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    release_id: NonBlank
    validation_reference: NonBlank
    task: Literal[TASK, glaucoma.TASK]
    task_version: Literal[TASK_VERSION, PROBE_VERSION, glaucoma.VERSION]
    model_revision: Literal[MODEL_REVISION]
    preprocess_version: Literal[PREPROCESS_VERSION]
    view_check_version: Literal[VIEW_CHECK_VERSION]
    vision_model: NonBlank
    required_views: Annotated[tuple[View, ...], Field(min_length=1, max_length=2)]
    threshold: Annotated[float, Field(strict=True)]

    @model_validator(mode="after")
    def check_probe_profile(self):
        if self.task == glaucoma.TASK:
            if self.task_version != glaucoma.VERSION or self.required_views != glaucoma.REQUIRED_VIEWS:
                raise ValueError("青光眼相关影像检查须使用对应模型版本并检查视盘")
            return self
        if self.task_version == glaucoma.VERSION:
            raise ValueError("患者发布任务和版本不匹配")
        if self.task_version == PROBE_VERSION and (
            self.threshold != PROBE_THRESHOLD or set(self.required_views) != {"macula", "optic_disc"}
        ):
            raise ValueError("线性分类器试用须使用冻结阈值并检查黄斑与视盘")
        return self

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


def load_patient_release(task: str = TASK, *, vision_model: str | None = None) -> PatientRelease | None:
    if task == glaucoma.TASK:
        path = config.FUNDUS_GLAUCOMA_PATIENT_RELEASE if config.FUNDUS_RESEARCH_GLAUCOMA else ""
        version = glaucoma.VERSION
    else:
        path = config.FUNDUS_PATIENT_RELEASE
        version = active_task_version()
    if not path:
        return None
    try:
        release = PatientRelease.model_validate_json(Path(path).read_bytes())
    except (OSError, ValidationError):
        logging.getLogger(__name__).warning("fundus_patient_release_invalid")
        return None
    current_vision = vision_model or config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL
    return release if (release.task, release.task_version, release.vision_model) == (task, version, current_vision) else None


def matching_release(job, fingerprint: str | None = None) -> PatientRelease | None:
    release = load_patient_release(job["task"])
    if release and (fingerprint is None or fingerprint == release.fingerprint) and (
        job["task_version"], job["model_revision"], job["preprocess_version"],
    ) == (release.task_version, release.model_revision, release.preprocess_version):
        return release
    return None


def score_threshold(task_version: str, release: PatientRelease | None) -> float | None:
    if release:
        return release.threshold
    return PROBE_THRESHOLD if task_version == PROBE_VERSION else None


def trial_reply(label: str, score: float, threshold: float | None) -> str:
    displayed_score = f"{score:.4f}"
    if threshold is None:
        comparison = "复核阈值待定，本次只展示模型评分。"
    else:
        displayed_threshold = f"{threshold:.4f}"
        if float(displayed_score) == float(displayed_threshold) and score != threshold:
            displayed_score, displayed_threshold = repr(score), repr(threshold)
        outcome = ("达到复核阈值，提示值得眼科医生复核。" if score >= threshold
                   else "未达到复核阈值，本次仍无法据此排除相关病变。")
        comparison = f"复核阈值 {displayed_threshold}。{outcome}"
    return (
        f"AI 试用结果 · {label}。影像评分 {displayed_score}，{comparison}"
        "分数越高，表示照片越符合该项目的目标影像特征。分数没有患病概率的含义。"
    )


def interpret(job, release: PatientRelease | None) -> dict | None:
    score = job["score"]
    if score is None or not isfinite(score):
        return None
    threshold = score_threshold(job["task_version"], release)
    if threshold is None:
        signal = "threshold_pending"
    elif job["task_version"] == TASK_VERSION:
        signal = "signal_detected" if score >= threshold else "signal_not_detected"
    else:
        signal = "trial_review_suggested" if score >= threshold else "trial_inconclusive"
    label = "青光眼相关视盘影像信号" if job["task"] == glaucoma.TASK else "糖网相关影像信号"
    result = {
        "research_status": signal,
        "approved_reply": trial_reply(label, score, threshold),
        "score": score,
        "threshold": threshold,
    }
    if release:
        result.update(release_id=release.release_id, release_fingerprint=release.fingerprint)
    return result
