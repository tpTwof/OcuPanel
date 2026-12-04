"""Bridge chat to the durable research job for the approved photo."""

from collections.abc import Callable
from time import monotonic, sleep

from core import config
from core.exceptions import ApplicationError
from modules.files.service import approved_fundus_photo, fundus_research_photo

from . import repository
from .catalog import FUNDUS_SKILLS, SKILL_DESCRIPTIONS, FundusSkill, label_for, tasks_for
from .jobs import submit_in_transaction, worker_supports_task
from .patient_result import interpret, matching_release, task_has_active_threshold
from .service import TASK

CONSENT_NOTICE = (
    "照片类型、画质与解剖区域可见性由平台在线视觉模型辅助核验；"
    "放行后的专项影像分析在服务端模型执行。附件按账号留存期（365 天）保管，可随时删除。"
)


def skill_enabled_for_patient(skill: FundusSkill) -> bool:
    """Determine whether a fundus skill should be exposed to patients."""
    if config.FUNDUS_ENABLED_SKILLS:
        return skill in config.FUNDUS_ENABLED_SKILLS
    if skill == "fundus":
        return True
    if not config.FUNDUS_RESEARCH_ASSETS:
        return False
    tasks = tasks_for(skill)
    if config.FUNDUS_PATIENT_VISIBILITY == "hidden":
        if not any(task_has_active_threshold(task) for task in tasks):
            return False
    return all(worker_supports_task(task) for task in tasks)


def list_patient_skills() -> dict:
    """Return available fundus skills and processing disclosure for authenticated chat UI."""
    skills = []
    for skill_id, (name, tasks) in FUNDUS_SKILLS.items():
        if not skill_enabled_for_patient(skill_id):
            continue
        skills.append({
            "id": skill_id,
            "name": name,
            "description": SKILL_DESCRIPTIONS[skill_id],
            "fundus": True,
            "tasks": list(tasks_for(skill_id)),
            "second_layer_ready": bool(config.FUNDUS_RESEARCH_ASSETS) and all(
                worker_supports_task(task) for task in tasks_for(skill_id)
            ),
        })
    return {
        "skills": skills,
        "visibility": config.FUNDUS_PATIENT_VISIBILITY,
        "online_vision_disclosure": CONSENT_NOTICE,
    }


def enqueue_research_if_enabled(user_id: str, session_id: str, attachment_id: str,
                               reviewed_at: float, *, task: str = TASK,
                               vision_model: str | None = None) -> str | None:
    if not config.FUNDUS_RESEARCH_ASSETS:
        return None
    if not worker_supports_task(task):
        return None
    try:
        job = submit_in_transaction(
            user_id, session_id, attachment_id, reviewed_at=reviewed_at,
            task=task, vision_model=vision_model,
        )
        return job.get("id")
    except ApplicationError as error:
        if error.status_code != 404:
            raise
        return None


def wait_for_research(user_id: str, session_id: str, attachment_id: str, job_id: str, *,
                      progress: Callable[[str], None] | None,
                      keep_waiting: Callable[[], None],
                      release_fingerprint: str | None = None, deadline: float | None = None,
                      vision_model: str | None = None) -> dict:
    started = monotonic()
    deadline = started + 70 if deadline is None else deadline
    last_state = None
    next_heartbeat = 0.0
    while True:
        now = monotonic()
        if now >= next_heartbeat:
            keep_waiting()
            next_heartbeat = now + 5
        job = repository.chat_job(job_id, user_id, session_id, attachment_id)
        if job is None:
            return {"research_status": "unavailable"}
        state = job["status"]
        if state in {"completed", "ungradable", "failed"}:
            if not fundus_research_photo(
                user_id, session_id, attachment_id, reviewed_at=job["reviewed_at"], vision_model=vision_model,
            ):
                return {"research_status": "unavailable"}
            if state == "completed":
                release = matching_release(job, release_fingerprint) if release_fingerprint else None
                report = interpret(job, release)
                if report:
                    return {**report, "research_job_id": job_id}
                return {"research_status": "ungradable", "research_reason": "图像无法判读"}
            if state == "ungradable":
                reason = "照片未覆盖本次检查需要的区域" if job["reason"] == "required_field_missing" else "图像无法判读"
                return {"research_status": "ungradable", "research_reason": reason}
            return {"research_status": "retry"}
        if now >= deadline:
            return {"research_status": "retry"}
        if progress and state != last_state and (state == "running" or now - started >= 2):
            name = label_for(job["task"])
            progress(f"照片可用于后续检查，{name}检查正在等待开始。" if state == "queued"
                     else f"照片已通过画质检查，正在进行{name}相关分析。")
            last_state = state
        sleep(min(0.5, max(0.0, deadline - monotonic())))


def confirm_patient_result(user_id: str, session_id: str, attachment_id: str, result: dict, *,
                           vision_model: str | None = None) -> None:
    """Recheck the score, any threshold revision and the approved original before writing."""
    job = repository.chat_job(result["job_id"], user_id, session_id, attachment_id)
    if job is not None and job["status"] == "completed":
        fingerprint = result.get("release_fingerprint")
        release = matching_release(job, fingerprint) if fingerprint else None
        report = interpret(job, release)
        if report and (report["research_status"], report["score"], report["threshold"],
                       report.get("release_fingerprint")) == (
            result["signal"], result["score"], result["threshold"], fingerprint,
        ) and approved_fundus_photo(
            user_id, session_id, attachment_id, reviewed_at=job["reviewed_at"], vision_model=vision_model,
        ):
            return
    raise ApplicationError(409, "眼底检查结果已失效，请重新分析")
