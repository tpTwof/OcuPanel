"""Run local FLAIR work with a deadline outside the HTTP process."""

from dataclasses import replace
from multiprocessing import get_context
from pathlib import Path
from time import monotonic, sleep

from .flair import FlairScorer
from .jobs import active_task_version, run_next
from .linear_probe import PROBE_VERSION, build_scorer
from .service import TASK_VERSION, ResearchResult, score_photos


def _infer(send, assets: Path, attachment_id: str, photo: bytes, task_version: str) -> None:
    def score(images):
        from torch import set_num_threads

        set_num_threads(4)
        flair = FlairScorer(assets)
        scorer = build_scorer(flair) if task_version == PROBE_VERSION else flair
        return scorer(images)

    with send:
        result, = score_photos([(attachment_id, photo)], score)
        send.send(replace(result, task_version=task_version))


def infer_with_deadline(assets: Path, attachment_id: str, photo: bytes, timeout: float, *,
                        task_version: str = TASK_VERSION) -> ResearchResult:
    context = get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_infer, args=(send, assets, attachment_id, photo, task_version), daemon=True)
    with receive, send:
        deadline = monotonic() + timeout
        try:
            process.start()
        except OSError:
            return ResearchResult(attachment_id, "failed", "inference_failed", task_version=task_version)
        send.close()
        try:
            if receive.poll(max(0, deadline - monotonic())):
                return receive.recv()
            return ResearchResult(attachment_id, "failed", "inference_timeout", task_version=task_version)
        except (EOFError, OSError):
            return ResearchResult(attachment_id, "failed", "inference_failed", task_version=task_version)
        finally:
            process.join(timeout=0.2)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


def work(assets: Path, timeout: float, *, once: bool) -> None:
    task_version = active_task_version()

    def infer(attachment_id, photo):
        return infer_with_deadline(assets, attachment_id, photo, timeout, task_version=task_version)

    while True:
        processed = run_next(infer, timeout, task_version=task_version)
        if once:
            return
        if not processed:
            sleep(1)
