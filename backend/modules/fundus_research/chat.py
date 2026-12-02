"""Optional local research inference for a completed chat skill check."""

from functools import lru_cache
from pathlib import Path
from threading import Lock

from core import config
from core.exceptions import ApplicationError
from modules.files.repository import save_fundus_research_result

from .flair import MODEL_REVISION, FlairScorer
from .service import check_attachment

_load_lock = Lock()


@lru_cache(maxsize=1)
def _scorer(path: str) -> FlairScorer:
    return FlairScorer(Path(path))


def run_research_if_enabled(user_id: str, session_id: str, attachment_id: str, reviewed_at: float) -> None:
    path = config.FUNDUS_RESEARCH_ASSETS
    if not path:
        return

    def score(images):
        with _load_lock:
            scorer = _scorer(path)
        return scorer(images)

    try:
        result = check_attachment(user_id, session_id, attachment_id, score, reviewed_at=reviewed_at)
    except ApplicationError as error:
        if error.status_code == 404:
            return
        raise
    if result.status != "not_eligible":
        save_fundus_research_result(
            attachment_id, reviewed_at, MODEL_REVISION, result.task_version,
            result.status, result.reason, result.score,
        )
