"""The photo tasks available to each eye-analysis skill."""

from dataclasses import dataclass
from typing import Literal

from core import config

from . import amd, glaucoma, pathologic_myopia, retinitis_pigmentosa
from .service import TASK


@dataclass(frozen=True)
class PromptTask:
    version: str
    label: str
    views: tuple[str, ...]
    prompts: tuple[str, str]


PROMPT_TASKS = {
    glaucoma.TASK: PromptTask(glaucoma.VERSION, "青光眼相关视盘影像信号", glaucoma.REQUIRED_VIEWS, glaucoma.PROMPTS),
    amd.TASK: PromptTask(amd.VERSION, "年龄相关黄斑变性影像信号", amd.REQUIRED_VIEWS, amd.PROMPTS),
    pathologic_myopia.TASK: PromptTask(
        pathologic_myopia.VERSION, "病理性近视相关眼底改变", pathologic_myopia.REQUIRED_VIEWS, pathologic_myopia.PROMPTS,
    ),
    retinitis_pigmentosa.TASK: PromptTask(
        retinitis_pigmentosa.VERSION, "视网膜色素变性相关影像信号",
        retinitis_pigmentosa.REQUIRED_VIEWS, retinitis_pigmentosa.PROMPTS,
    ),
}

FundusSkill = Literal[
    "fundus", "fundus_vascular", "fundus_optic_disc", "fundus_macular", "fundus_myopia", "fundus_peripheral",
]

FUNDUS_SKILLS = {
    "fundus": ("眼底分析", (TASK,)),
    "fundus_vascular": ("眼底血管分析", (TASK,)),
    "fundus_optic_disc": ("视盘与视神经分析", (glaucoma.TASK,)),
    "fundus_macular": ("黄斑分析", (amd.TASK,)),
    "fundus_myopia": ("近视相关眼底分析", (pathologic_myopia.TASK,)),
    "fundus_peripheral": ("周边视网膜分析", (retinitis_pigmentosa.TASK,)),
}


def tasks_for(skill: FundusSkill) -> tuple[str, ...]:
    tasks = FUNDUS_SKILLS[skill][1]
    if skill == "fundus" and config.FUNDUS_RESEARCH_GLAUCOMA:
        return *tasks, glaucoma.TASK
    return tasks


def label_for(task: str) -> str:
    return "糖网相关影像信号" if task == TASK else PROMPT_TASKS[task].label
