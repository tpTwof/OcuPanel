"""Submit, read and execute versioned research work for an approved original."""

from collections.abc import Callable
from sqlite3 import Row

from core import db
from core.exceptions import ApplicationError
from modules.files.service import approved_fundus_photo

from . import repository
from .catalog import PROMPT_TASKS
from .flair import MODEL_REVISION, PREPROCESS_VERSION
from .patient_result import active_task_version, matching_release, score_threshold
from .service import TASK, ResearchResult


def _task_version(task: str) -> str:
    if task == TASK:
        return active_task_version()
    if task in PROMPT_TASKS:
        return PROMPT_TASKS[task].version
    raise ValueError("未知眼底分析任务")


def submit(user_id: str, session_id: str, attachment_id: str, *, reviewed_at: float | None = None,
           retry: bool = False, missing_required_field: bool = False, task: str = TASK) -> dict:
    with db.transaction():
        return submit_in_transaction(user_id, session_id, attachment_id, reviewed_at=reviewed_at,
                                     retry=retry, missing_required_field=missing_required_field, task=task)


def submit_in_transaction(user_id: str, session_id: str, attachment_id: str, *,
                          reviewed_at: float | None = None, retry: bool = False,
                          missing_required_field: bool = False, task: str = TASK) -> dict:
    approved = approved_fundus_photo(user_id, session_id, attachment_id, reviewed_at=reviewed_at)
    if approved is None:
        return {"status": "not_eligible", "reason": "first_layer_not_approved"}
    review, _ = approved
    task_version = _task_version(task)
    key = (attachment_id, review["started_at"], task_version, MODEL_REVISION, PREPROCESS_VERSION)
    job = repository.find(*key)
    if job is None and not retry:
        status = "ungradable" if missing_required_field else "queued"
        reason = "required_field_missing" if missing_required_field else None
        repository.create(db.new_id(), attachment_id, review["started_at"], review["image_sha256"],
                          task, task_version, MODEL_REVISION, PREPROCESS_VERSION, status, reason, db.now())
    elif job is not None and retry:
        repository.retry(job["id"], db.now())
    return _describe(repository.find(*key))


def status(user_id: str, session_id: str, attachment_id: str, *, task: str = TASK) -> dict:
    with db.transaction(write=False):
        approved = approved_fundus_photo(user_id, session_id, attachment_id)
        if approved is None:
            return {"status": "not_eligible", "reason": "first_layer_not_approved"}
        review, _ = approved
        return _describe(repository.find(
            attachment_id, review["started_at"], _task_version(task), MODEL_REVISION, PREPROCESS_VERSION,
        ))


def _describe(job: Row | None) -> dict:
    if job is None:
        return {"status": "not_submitted"}
    fields = dict(job)
    fields.pop("lease_until")
    threshold = score_threshold(fields["task_version"], matching_release(job))
    signal = None
    score = fields["score"]
    if fields["status"] == "completed" and score is not None:
        signal = ("threshold_pending" if threshold is None else
                  "meets_threshold" if score >= threshold else "unresolved")
    return {**fields, "threshold": threshold, "threshold_version": fields["task_version"] if threshold is not None
            else None, "signal": signal, "ai_generated": True}


def _current_photo(job: dict) -> bytes | None:
    try:
        approved = approved_fundus_photo(
            job["owner_user_id"], job["session_id"], job["attachment_id"], reviewed_at=job["reviewed_at"],
        )
    except ApplicationError as error:
        if error.status_code == 404:
            return None
        raise
    if approved is not None and approved[0]["image_sha256"] == job["image_sha256"]:
        return approved[1]
    return None


def run_next(infer: Callable[[str, bytes], ResearchResult], timeout: float, *,
             task_version: str | None = None) -> bool:
    now = db.now()
    # Reserve time to stop the model process and revalidate before writing.
    job = repository.claim(now, now + timeout + 30, task_version or active_task_version(),
                           MODEL_REVISION, PREPROCESS_VERSION)
    if job is None:
        return False
    with db.transaction(write=False):
        photo = _current_photo(job)
    if photo is None:
        repository.discard(job["id"], job["attempt"])
        return True
    result = infer(job["attachment_id"], photo)
    with db.transaction():
        if _current_photo(job) is None:
            repository.discard(job["id"], job["attempt"])
        else:
            repository.finish(job["id"], job["attempt"], result.status, result.reason, result.score, db.now())
    return True
