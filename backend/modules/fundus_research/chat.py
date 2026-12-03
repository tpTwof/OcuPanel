"""Bridge chat to the durable research job for the approved photo."""

from collections.abc import Callable
from sqlite3 import Row
from time import monotonic, sleep

from core import config
from core.exceptions import ApplicationError
from modules.files.service import approved_fundus_photo, fundus_research_photo

from . import repository
from .jobs import submit_in_transaction
from .patient_result import interpret, load_patient_release


def enqueue_research_if_enabled(user_id: str, session_id: str, attachment_id: str,
                               reviewed_at: float) -> str | None:
    if not config.FUNDUS_RESEARCH_ASSETS:
        return None
    try:
        job = submit_in_transaction(user_id, session_id, attachment_id, reviewed_at=reviewed_at)
        return job.get("id")
    except ApplicationError as error:
        if error.status_code != 404:
            raise
        return None


def wait_for_research(user_id: str, session_id: str, attachment_id: str, job_id: str, *,
                      progress: Callable[[str], None] | None,
                      keep_waiting: Callable[[], None],
                      release_fingerprint: str | None = None) -> dict[str, str]:
    started = monotonic()
    deadline = started + 70
    last_state = None
    next_heartbeat = 0.0
    while monotonic() < deadline:
        now = monotonic()
        if now >= next_heartbeat:
            keep_waiting()
            next_heartbeat = now + 5
        job = repository.chat_job(job_id, user_id, session_id, attachment_id)
        if job is None:
            return {"research_status": "unavailable"}
        state = job["status"]
        if state in {"completed", "ungradable", "failed"}:
            if not fundus_research_photo(user_id, session_id, attachment_id, reviewed_at=job["reviewed_at"]):
                return {"research_status": "unavailable"}
            if state == "completed":
                report = _released_result(job, release_fingerprint)
                return {**report, "research_job_id": job_id} if report else {"research_status": "completed_research"}
            if state == "ungradable":
                reason = "照片未覆盖本次检查需要的区域" if job["reason"] == "required_field_missing" else "图像无法判读"
                return {"research_status": "ungradable", "research_reason": reason}
            return {"research_status": "retry"}
        if progress and state != last_state and (state == "running" or now - started >= 2):
            progress("照片可用于后续检查，糖网影像检查正在等待开始。" if state == "queued"
                     else "照片已通过画质检查，正在进行糖网相关影像分析。")
            last_state = state
        sleep(min(0.5, max(0.0, deadline - monotonic())))
    return {"research_status": "retry"}


def _released_result(job: Row, release_fingerprint: str | None) -> dict[str, str] | None:
    release = load_patient_release() if release_fingerprint else None
    if release and release.fingerprint == release_fingerprint and (
        job["task"], job["task_version"], job["model_revision"], job["preprocess_version"],
    ) == (release.task, release.task_version, release.model_revision, release.preprocess_version):
        return interpret(job["score"], release)
    return None


def confirm_patient_result(user_id: str, session_id: str, attachment_id: str, result: dict[str, str]) -> None:
    """Recheck the release and approved original in the reply's write transaction."""
    job = repository.chat_job(result["job_id"], user_id, session_id, attachment_id)
    if job is not None and job["status"] == "completed":
        report = _released_result(job, result["release_fingerprint"])
        if report and report["research_status"] == result["signal"] and approved_fundus_photo(
            user_id, session_id, attachment_id, reviewed_at=job["reviewed_at"],
        ):
            return
    raise ApplicationError(409, "眼底检查结果已失效，请重新分析")
