"""Run local FLAIR work with a persistent model worker, feature reuse, and deadline protection."""

from collections.abc import Sequence
from dataclasses import replace
from math import isfinite
from multiprocessing import get_context
from pathlib import Path
from time import monotonic, sleep
import uuid

from core import db

from . import repository
from .catalog import PROMPT_TASKS
from .flair import MODEL_REVISION, PREPROCESS_VERSION, FlairScorer
from .jobs import run_next_batch
from .linear_probe import PROBE_VERSION, build_scorer
from .patient_result import active_task_version
from .service import TASK, TASK_VERSION, ResearchResult, UnreadablePhoto, score_photos


class MultiTaskScorer:
    """Loads FLAIR once and scores multiple task heads from a single image_features pass."""

    def __init__(self, assets: Path) -> None:
        from torch import set_num_threads
        from pathlib import Path as _Path
        import json

        set_num_threads(4)
        self.flair = FlairScorer(assets)
        self._task_text_features: dict[str, tuple[str, object]] = {}
        for task_id, spec in PROMPT_TASKS.items():
            self._task_text_features[spec.version] = (task_id, self.flair.encode_prompt_pair(spec.prompts))
        profile = json.loads(
            _Path(__file__).with_name("flair_linear_probe_weights.json").read_text(encoding="utf-8")
        )
        self._probe_beta = self.flair.torch.tensor(profile["beta"], dtype=self.flair.torch.float64)
        self._probe_intercept = float(profile["intercept"])

    def score_attachment(self, attachment_id: str, photo: bytes,
                         task_versions: Sequence[str]) -> dict[str, ResearchResult]:
        versions = list(dict.fromkeys(task_versions))
        if not versions:
            return {}
        try:
            features = self.flair.image_features([photo])
            base_logits = self.flair.logits(features)
        except UnreadablePhoto:
            return {
                version: ResearchResult(
                    attachment_id, "ungradable", "unreadable_image",
                    task=self._task_id(version), task_version=version,
                )
                for version in versions
            }
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            reason = {
                FileNotFoundError: "model_asset_missing",
                TimeoutError: "inference_timeout",
                ModuleNotFoundError: "model_dependency_missing",
                ImportError: "model_dependency_missing",
            }.get(type(error), "inference_failed")
            return {
                version: ResearchResult(
                    attachment_id, "failed", reason,
                    task=self._task_id(version), task_version=version,
                )
                for version in versions
            }

        results: dict[str, ResearchResult] = {}
        with self.flair.torch.inference_mode():
            for version in versions:
                task_id = self._task_id(version)
                if version == PROBE_VERSION:
                    raw = float((features.double() @ self._probe_beta + self._probe_intercept)[0].item())
                elif version == TASK_VERSION:
                    raw = float((base_logits[0, 1] - base_logits[0, 0]).item())
                elif version in self._task_text_features:
                    _, pair_features = self._task_text_features[version]
                    pair_logits = (pair_features @ features.T).T * self.flair.scale
                    raw = float((pair_logits[0, 1] - pair_logits[0, 0]).item())
                else:
                    results[version] = ResearchResult(
                        attachment_id, "failed", "inference_failed", task=task_id, task_version=version,
                    )
                    continue
                if not isfinite(raw):
                    results[version] = ResearchResult(
                        attachment_id, "failed", "non_finite_score", task=task_id, task_version=version,
                    )
                else:
                    results[version] = ResearchResult(
                        attachment_id, "completed", score=raw, task=task_id, task_version=version,
                    )
        return results

    def _task_id(self, version: str) -> str:
        if version in {TASK_VERSION, PROBE_VERSION}:
            return TASK
        if version in self._task_text_features:
            return self._task_text_features[version][0]
        return TASK


def _infer_single(send, assets: Path, attachment_id: str, photo: bytes, task_version: str) -> None:
    task_id, task = next(((key, task) for key, task in PROMPT_TASKS.items() if task.version == task_version),
                         (None, None))

    def score(images):
        from torch import set_num_threads

        set_num_threads(4)
        if task:
            flair = FlairScorer(assets, extra_prompts=task.prompts)
            negative, positive = flair.logits(flair.image_features(images))[:, -2:].unbind(dim=1)
            return (positive - negative).tolist()
        flair = FlairScorer(assets)
        scorer = build_scorer(flair) if task_version == PROBE_VERSION else flair
        return scorer(images)

    with send:
        result, = score_photos([(attachment_id, photo)], score)
        send.send(replace(result, task_version=task_version, task=task_id or result.task))


def infer_with_deadline(assets: Path, attachment_id: str, photo: bytes, timeout: float, *,
                        task_version: str = TASK_VERSION) -> ResearchResult:
    context = get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_infer_single, args=(send, assets, attachment_id, photo, task_version), daemon=True)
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


def _persistent_child_loop(conn, assets: Path) -> None:
    try:
        scorer = MultiTaskScorer(assets)
    except Exception as error:
        reason = {
            FileNotFoundError: "model_asset_missing",
            ModuleNotFoundError: "model_dependency_missing",
            ImportError: "model_dependency_missing",
        }.get(type(error), "inference_failed")
        with conn:
            conn.send(("init_error", reason))
        return
    with conn:
        conn.send(("ready", None))
        while True:
            try:
                command = conn.recv()
            except EOFError:
                break
            if command is None:
                break
            attachment_id, photo, task_versions = command
            conn.send(("result", scorer.score_attachment(attachment_id, photo, task_versions)))


class PersistentInferenceProcess:
    """Keeps a child process with loaded FLAIR weights alive across jobs; kills and respawns on timeout."""

    def __init__(self, assets: Path, startup_timeout: float = 60.0) -> None:
        self.assets = assets
        self.startup_timeout = startup_timeout
        self._ctx = get_context("spawn")
        self._process = None
        self._conn = None
        self._init_error: str | None = None

    def _ensure_started(self, timeout: float) -> str | None:
        if self._process is not None and self._process.is_alive() and self._conn is not None:
            return None
        self.close()
        parent_conn, child_conn = self._ctx.Pipe(duplex=True)
        process = self._ctx.Process(target=_persistent_child_loop, args=(child_conn, self.assets), daemon=True)
        try:
            process.start()
        except OSError:
            parent_conn.close()
            child_conn.close()
            return "inference_failed"
        child_conn.close()
        wait_window = max(timeout, self.startup_timeout)
        try:
            if not parent_conn.poll(wait_window):
                self._terminate(process, parent_conn)
                return "inference_timeout"
            tag, payload = parent_conn.recv()
        except (EOFError, OSError):
            self._terminate(process, parent_conn)
            return "inference_failed"
        if tag == "init_error":
            self._terminate(process, parent_conn)
            return payload or "inference_failed"
        self._process = process
        self._conn = parent_conn
        return None

    @staticmethod
    def _terminate(process, conn) -> None:
        try:
            conn.close()
        except OSError:
            pass
        process.join(timeout=0.2)
        if process.is_alive():
            process.kill()
            process.join()
        process.close()

    def infer_batch(self, attachment_id: str, photo: bytes,
                    task_versions: Sequence[str], timeout: float) -> dict[str, ResearchResult]:
        versions = list(dict.fromkeys(task_versions))
        deadline = monotonic() + timeout
        init_err = self._ensure_started(timeout)
        if init_err is not None:
            return {
                v: ResearchResult(attachment_id, "failed", init_err, task_version=v)
                for v in versions
            }
        remaining = max(0.0, deadline - monotonic())
        try:
            self._conn.send((attachment_id, photo, versions))
            if self._conn.poll(remaining):
                tag, payload = self._conn.recv()
                if tag == "result" and isinstance(payload, dict):
                    return payload
                self.close()
                return {
                    v: ResearchResult(attachment_id, "failed", "inference_failed", task_version=v)
                    for v in versions
                }
            # Timed out: terminate wedged child so the next job gets a clean process.
            self.close()
            return {
                v: ResearchResult(attachment_id, "failed", "inference_timeout", task_version=v)
                for v in versions
            }
        except (EOFError, OSError):
            self.close()
            return {
                v: ResearchResult(attachment_id, "failed", "inference_failed", task_version=v)
                for v in versions
            }

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.send(None)
            except OSError:
                pass
        if self._process is not None and self._conn is not None:
            self._terminate(self._process, self._conn)
        self._process = None
        self._conn = None


def supported_versions() -> tuple[str, ...]:
    return (active_task_version(), *(task.version for task in PROMPT_TASKS.values()))


def work(assets: Path, timeout: float, *, once: bool, worker_id: str | None = None) -> None:
    ident = worker_id or f"worker-{uuid.uuid4().hex[:12]}"
    versions = supported_versions()
    runner = PersistentInferenceProcess(assets, startup_timeout=max(timeout, 30.0))
    try:
        while True:
            repository.record_heartbeat(ident, MODEL_REVISION, PREPROCESS_VERSION, versions, db.now())
            count = run_next_batch(
                lambda attachment_id, photo, req_versions: runner.infer_batch(
                    attachment_id, photo, req_versions, timeout,
                ),
                timeout,
                versions,
            )
            if once:
                return
            if count == 0:
                sleep(1)
    finally:
        runner.close()
        repository.remove_heartbeat(ident)
