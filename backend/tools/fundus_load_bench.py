"""Throughput and latency benchmark for concurrent second-layer fundus jobs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter

from PIL import Image

from core import db
from database import init_db
from modules.files import service as files
from modules.files.models import Identity
from modules.fundus_research import glaucoma, jobs, repository, worker
from modules.fundus_research.chat import wait_for_research
from modules.fundus_research.flair import MODEL_REVISION, PREPROCESS_VERSION
from modules.fundus_research.service import TASK, ResearchResult


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, int(round((len(sorted_values) - 1) * q)))
    return sorted_values[idx]


def run_benchmark(*, sessions_count: int = 8, tasks_per_photo: int = 2,
                  assets: Path | None = None, simulated_ms: float = 15.0) -> dict:
    with TemporaryDirectory() as folder:
        db_path = Path(folder) / "bench.db"
        old_db = db.DB_PATH
        db.DB_PATH = db_path
        try:
            init_db()
            user_id = db.new_id()
            now = db.now()
            with db.connect() as conn:
                conn.execute(
                    "INSERT INTO users (id, username, password_hash, display_name, created_at) "
                    "VALUES (?, 'bench_user', 'unused', 'Bench', ?)",
                    (user_id, now),
                )
                session_id = db.new_id()
                conn.execute(
                    "INSERT INTO care_sessions (id, user_id, title, status, created_at, updated_at) "
                    "VALUES (?, ?, 'bench', 'active', ?, ?)",
                    (session_id, user_id, now, now),
                )

            buf = io.BytesIO()
            Image.new("RGB", (256, 256), (120, 60, 40)).save(buf, format="JPEG")
            raw_photo = buf.getvalue()

            selected_tasks = (TASK, glaucoma.TASK)[:tasks_per_photo]
            versions = [jobs._task_version(t) for t in selected_tasks]
            stop_event = Event()

            if assets is not None:
                runner = worker.PersistentInferenceProcess(assets)

                def infer_multi(att_id, photo, req_versions):
                    return runner.infer_batch(att_id, photo, req_versions, 60.0)
            else:
                runner = None

                def infer_multi(att_id, _photo, req_versions):
                    from time import sleep

                    sleep(simulated_ms / 1000.0)
                    return {
                        v: ResearchResult(att_id, "completed", score=0.35, task_version=v)
                        for v in req_versions
                    }

            def background_worker():
                while not stop_event.is_set():
                    repository.record_heartbeat("bench-worker", MODEL_REVISION, PREPROCESS_VERSION, versions, db.now())
                    claimed = jobs.run_next_batch(infer_multi, 60.0, versions)
                    if claimed == 0:
                        stop_event.wait(0.02)

            worker_thread = Thread(target=background_worker, daemon=True)
            worker_thread.start()

            def client_turn(index: int) -> tuple[float, bool]:
                uploaded = files.upload(Identity(user_id=user_id, guest_hash=None), session_id,
                                        f"bench-{index}.jpg", raw_photo)
                att_id = uploaded.attachment_id
                started_at = db.now() + index * 0.001
                files.record_fundus_review(
                    user_id, session_id, att_id, raw_photo, "fundus", "good", True, started_at,
                )
                t0 = perf_counter()
                job_ids = [
                    jobs.submit(user_id, session_id, att_id, reviewed_at=started_at, task=t)["id"]
                    for t in selected_tasks
                ]
                ok = True
                deadline = perf_counter() + 70.0
                for jid in job_ids:
                    res = wait_for_research(
                        user_id, session_id, att_id, jid,
                        progress=None, keep_waiting=lambda: None, deadline=deadline,
                    )
                    ok &= res.get("research_status") not in {"retry", "unavailable"}
                return perf_counter() - t0, ok

            wall_start = perf_counter()
            with ThreadPoolExecutor(max_workers=min(sessions_count, 8)) as pool:
                outcomes = list(pool.map(client_turn, range(sessions_count)))
            total_wall = perf_counter() - wall_start
            stop_event.set()
            worker_thread.join(timeout=5.0)
            if runner is not None:
                runner.close()

            latencies = sorted(lat for lat, _ in outcomes)
            completed = sum(1 for _, ok in outcomes if ok)
            return {
                "mode": "real_flair" if assets else "simulated",
                "sessions": sessions_count,
                "tasks_per_photo": len(selected_tasks),
                "total_jobs": sessions_count * len(selected_tasks),
                "completed_sessions": completed,
                "completion_rate_within_70s": completed / sessions_count if sessions_count else 1.0,
                "wall_seconds": round(total_wall, 4),
                "p50_seconds": round(median(latencies), 4) if latencies else 0.0,
                "p95_seconds": round(_percentile(latencies, 0.95), 4),
                "max_seconds": round(max(latencies, default=0.0), 4),
            }
        finally:
            db.DB_PATH = old_db


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=int, default=8)
    parser.add_argument("--tasks-per-photo", type=int, choices=[1, 2], default=2)
    parser.add_argument("--assets", type=Path, default=None)
    parser.add_argument("--simulated-ms", type=float, default=15.0)
    args = parser.parse_args()
    report = run_benchmark(
        sessions_count=args.sessions,
        tasks_per_photo=args.tasks_per_photo,
        assets=args.assets,
        simulated_ms=args.simulated_ms,
    )
    print(json.dumps(report, indent=2))
    return 0 if report["completion_rate_within_70s"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
