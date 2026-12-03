"""Interpret a completed score only within a versioned patient release."""

import logging
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from core import config

from .flair import MODEL_REVISION, PREPROCESS_VERSION
from .jobs import active_task_version
from .linear_probe import PROBE_THRESHOLD, PROBE_VERSION
from .service import TASK, TASK_VERSION

VIEW_CHECK_VERSION = "fundus-required-views-v1"
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
View = Literal["macula", "optic_disc"]
Signal = Literal["signal_detected", "signal_not_detected", "trial_review_suggested", "trial_inconclusive"]

PATIENT_REPLY: dict[Signal, str] = {
    "signal_detected": (
        "这张照片提示有与中度及以上糖尿病视网膜病变相关的影像信号，建议由眼科医生进一步评估。"
    ),
    "signal_not_detected": (
        "本张照片未提示中度及以上糖尿病视网膜病变的目标影像信号。"
        "这项单图结果只反映本次可判读的范围，糖尿病视网膜病变仍需结合眼科检查判断。"
    ),
    "trial_review_suggested": (
        "AI 试用结果：这张眼底照片提示有值得眼科医生复核的影像信号。"
        "试用模型可能误判，是否有糖尿病视网膜病变需要由眼科医生确认。"
    ),
    "trial_inconclusive": (
        "AI 试用结果：这张眼底照片暂时无法给出可靠的糖尿病视网膜病变判读。"
        "请按原计划进行眼科检查。"
    ),
}


class PatientRelease(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    release_id: NonBlank
    validation_reference: NonBlank
    task: Literal[TASK]
    task_version: Literal[TASK_VERSION, PROBE_VERSION]
    model_revision: Literal[MODEL_REVISION]
    preprocess_version: Literal[PREPROCESS_VERSION]
    view_check_version: Literal[VIEW_CHECK_VERSION]
    vision_model: NonBlank
    required_views: Annotated[tuple[View, ...], Field(min_length=1, max_length=2)]
    threshold: Annotated[float, Field(strict=True)]

    @model_validator(mode="after")
    def check_probe_profile(self):
        if self.task_version == PROBE_VERSION and (
            self.threshold != PROBE_THRESHOLD or set(self.required_views) != {"macula", "optic_disc"}
        ):
            raise ValueError("线性分类器试用须使用冻结阈值并检查黄斑与视盘")
        return self

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


def load_patient_release() -> PatientRelease | None:
    if not config.FUNDUS_PATIENT_RELEASE:
        return None
    try:
        release = PatientRelease.model_validate_json(Path(config.FUNDUS_PATIENT_RELEASE).read_bytes())
    except (OSError, ValidationError):
        logging.getLogger(__name__).warning("fundus_patient_release_invalid")
        return None
    return release if release.task_version == active_task_version() else None


def interpret(score: float | None, release: PatientRelease) -> dict[str, str] | None:
    if score is None or not isfinite(score):
        return None
    signal: Signal
    if release.task_version == PROBE_VERSION:
        signal = "trial_review_suggested" if score >= release.threshold else "trial_inconclusive"
    else:
        signal = "signal_detected" if score >= release.threshold else "signal_not_detected"
    return {
        "research_status": signal,
        "approved_reply": PATIENT_REPLY[signal],
        "release_id": release.release_id,
        "release_fingerprint": release.fingerprint,
    }
