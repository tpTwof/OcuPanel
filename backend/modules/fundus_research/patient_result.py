"""Format the same versioned eye-analysis result for chat and local queries."""

import logging
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from core import config

from . import amd, glaucoma, pathologic_myopia, retinitis_pigmentosa
from .catalog import PROMPT_TASKS, label_for, required_views_for
from .flair import MODEL_REVISION, PREPROCESS_VERSION
from .linear_probe import PROBE_THRESHOLD, PROBE_VERSION
from .service import TASK, TASK_VERSION

VIEW_CHECK_VERSION = "fundus-required-views-v1"
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
View = Literal["macula", "optic_disc", "peripheral_retina"]

PatientSignal = Literal[
    "signal_detected",
    "signal_not_detected",
    "trial_review_suggested",
    "trial_inconclusive",
    "threshold_pending",
]

SIGNAL_ALIASES: dict[str, PatientSignal] = {
    "meets_threshold": "trial_review_suggested",
    "unresolved": "trial_inconclusive",
    "below_threshold": "signal_not_detected",
}

ALL_TASKS = Literal[
    TASK,
    glaucoma.TASK,
    amd.TASK,
    pathologic_myopia.TASK,
    retinitis_pigmentosa.TASK,
]

ALL_VERSIONS = Literal[
    TASK_VERSION,
    PROBE_VERSION,
    glaucoma.VERSION,
    amd.VERSION,
    pathologic_myopia.VERSION,
    retinitis_pigmentosa.VERSION,
]


def active_task_version() -> str:
    return PROBE_VERSION if config.FUNDUS_RESEARCH_LINEAR_PROBE else TASK_VERSION


def expected_version_for(task: str) -> str:
    if task == TASK:
        return active_task_version()
    return PROMPT_TASKS[task].version


class PatientRelease(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    release_id: NonBlank
    validation_reference: NonBlank
    task: ALL_TASKS
    task_version: ALL_VERSIONS
    model_revision: Literal[MODEL_REVISION]
    preprocess_version: Literal[PREPROCESS_VERSION]
    view_check_version: Literal[VIEW_CHECK_VERSION]
    vision_model: NonBlank
    required_views: Annotated[tuple[View, ...], Field(min_length=1, max_length=3)]
    threshold: Annotated[float, Field(strict=True)]

    @model_validator(mode="after")
    def check_probe_profile(self):
        if self.task != TASK:
            spec = PROMPT_TASKS[self.task]
            if self.task_version != spec.version or tuple(self.required_views) != spec.views:
                raise ValueError(f"{spec.label}须使用对应模型版本并检查必要视野")
            return self
        if self.task_version not in {TASK_VERSION, PROBE_VERSION}:
            raise ValueError("患者发布任务和版本不匹配")
        if self.task_version == PROBE_VERSION and (
            self.threshold != PROBE_THRESHOLD or set(self.required_views) != {"macula", "optic_disc"}
        ):
            raise ValueError("线性分类器试用须使用冻结阈值并检查黄斑与视盘")
        return self

    @property
    def fingerprint(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


def _release_path_for(task: str) -> str:
    return {
        TASK: config.FUNDUS_PATIENT_RELEASE,
        glaucoma.TASK: config.FUNDUS_GLAUCOMA_PATIENT_RELEASE,
        amd.TASK: config.FUNDUS_AMD_PATIENT_RELEASE,
        pathologic_myopia.TASK: config.FUNDUS_MYOPIA_PATIENT_RELEASE,
        retinitis_pigmentosa.TASK: config.FUNDUS_PERIPHERAL_PATIENT_RELEASE,
    }.get(task, "")


def load_patient_release(task: str = TASK, *, vision_model: str | None = None) -> PatientRelease | None:
    if task != TASK and task not in PROMPT_TASKS:
        return None
    path = _release_path_for(task)
    if not path:
        return None
    version = expected_version_for(task)
    try:
        release = PatientRelease.model_validate_json(Path(path).read_bytes())
    except (OSError, ValidationError):
        logging.getLogger(__name__).warning("fundus_patient_release_invalid task=%s", task)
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


def classify_signal(score: float, threshold: float | None, task_version: str,
                    release: PatientRelease | None = None) -> PatientSignal:
    """Canonical unified status vocabulary across CLI status, chat replies, and metadata."""
    if threshold is None:
        return "threshold_pending"
    if task_version == PROBE_VERSION:
        return "trial_review_suggested" if score >= threshold else "trial_inconclusive"
    if release is not None:
        return "signal_detected" if score >= threshold else "signal_not_detected"
    return "trial_review_suggested" if score >= threshold else "trial_inconclusive"


def patient_score_visible(threshold: float | None) -> bool:
    """Whether raw model scores may be shown to patients."""
    if threshold is not None:
        return True
    return config.FUNDUS_PATIENT_VISIBILITY == "patient_trial"


def trial_reply(label: str, score: float, threshold: float | None, *,
                expose_uncalibrated_score: bool | None = None) -> str:
    show_raw = patient_score_visible(threshold) if expose_uncalibrated_score is None else expose_uncalibrated_score
    if threshold is None and not show_raw:
        return (
            f"AI 试用结果 · {label}。照片已完成研发模型的影像特征计算；"
            "该项目的临床复核阈值尚在独立验证中，当前不向患者展示未标定的原始分数，"
            "也不能据此判断或排除相关病变。"
        )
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
    signal = classify_signal(score, threshold, job["task_version"], release)
    visible = patient_score_visible(threshold)
    label = label_for(job["task"])
    result = {
        "research_status": signal,
        "approved_reply": trial_reply(label, score, threshold, expose_uncalibrated_score=visible),
        "score": score if visible else None,
        "threshold": threshold,
    }
    if release:
        result.update(release_id=release.release_id, release_fingerprint=release.fingerprint)
    return result


def task_has_active_threshold(task: str) -> bool:
    if load_patient_release(task) is not None:
        return True
    return task == TASK and config.FUNDUS_RESEARCH_LINEAR_PROBE
