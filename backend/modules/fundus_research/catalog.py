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

SKILL_DESCRIPTIONS: dict[FundusSkill, str] = {
    "fundus": "检查一张单眼彩色眼底原图的类型、画质与适用影像信号",
    "fundus_vascular": "检查后极部血管及糖网相关影像信号",
    "fundus_optic_disc": "检查视盘区域相关影像信号",
    "fundus_macular": "检查黄斑中央区域相关影像信号",
    "fundus_myopia": "检查病理性近视相关眼底改变信号",
    "fundus_peripheral": "上传能看清中周边视网膜的彩色眼底照进行分析",
}


def tasks_for(skill: FundusSkill) -> tuple[str, ...]:
    tasks = FUNDUS_SKILLS[skill][1]
    if skill == "fundus" and config.FUNDUS_RESEARCH_GLAUCOMA:
        return *tasks, glaucoma.TASK
    return tasks


def label_for(task: str) -> str:
    return "糖网相关影像信号" if task == TASK else PROMPT_TASKS[task].label


def required_views_for(task: str) -> tuple[str, ...]:
    """Single source of truth for anatomical views required by a task."""
    if task == TASK:
        return ("macula", "optic_disc")
    return PROMPT_TASKS[task].views
