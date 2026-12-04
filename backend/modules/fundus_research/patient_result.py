"""Format the same versioned eye-analysis result for chat and local queries."""

import logging
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from core import config

from . import amd, glaucoma, pathologic_myopia, retinitis_pigmentosa
from .catalog import PROMPT_TASKS, label_for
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
            raise ValueError("发布任务和版本不匹配")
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
    """Unified status vocabulary shared by web chat, message meta, and CLI status."""
    if threshold is None:
        return "threshold_pending"
    if task_version == PROBE_VERSION:
        return "trial_review_suggested" if score >= threshold else "trial_inconclusive"
    if release is not None:
        return "signal_detected" if score >= threshold else "signal_not_detected"
    return "trial_review_suggested" if score >= threshold else "trial_inconclusive"


def _score_method(task_version: str) -> str:
    if task_version == PROBE_VERSION:
        return "冻结的线性分类器对 FLAIR 图像特征进行加权求和并加上截距。分数越高，分类器对目标影像特征的响应越强。"
    return "FLAIR 计算照片与目标描述、对照描述的匹配分数，再用目标分减去对照分。正值表示更贴近目标描述，负值表示更贴近对照描述。"


def trial_reply(label: str, score: float, threshold: float | None, *,
                task_version: str) -> str:
    if threshold is None:
        comparison = "复核阈值待定，本次仅提供评分。"
    else:
        outcome = ("达到复核阈值，提示值得眼科医生复核。" if score >= threshold
                   else "未达到复核阈值，本次仍无法据此排除相关病变。")
        comparison = f"复核阈值 `{threshold!r}`。{outcome}"
    return (
        f"**AI 试用结果 · {label}**\n\n"
        f"- 原始影像评分：`{score!r}`\n"
        f"- 复核状态：{comparison}\n"
        f"- 分数说明：{_score_method(task_version)}"
        "评分仅用于同一项目内的影像分析，无法据此判断患病概率或病变严重程度。"
    )


def interpret(job, release: PatientRelease | None) -> dict | None:
    score = job["score"]
    if score is None or not isfinite(score):
        return None
    task_version = job["task_version"]
    threshold = score_threshold(task_version, release)
    signal = classify_signal(score, threshold, task_version, release)
    label = label_for(job["task"])
    result = {
        "research_status": signal,
        "task_version": task_version,
        "approved_reply": trial_reply(label, score, threshold, task_version=task_version),
        "score": score,
        "threshold": threshold,
    }
    if release:
        result.update(release_id=release.release_id, release_fingerprint=release.fingerprint)
    return result
