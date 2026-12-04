"""Local-only entry point for second-layer fundus research."""

import argparse
import json
from dataclasses import asdict, replace
from hashlib import sha256
from math import isfinite
from pathlib import Path
from time import perf_counter

from core import config, db
from core.exceptions import ApplicationError
from modules.fundus_research import jobs, worker
from modules.fundus_research.catalog import PROMPT_TASKS
from modules.fundus_research.evaluation import (
    Sample, calibrate, evaluate, evaluate_multi_task_false_alarm, validate_manifest,
)
from modules.fundus_research.flair import MODEL_REVISION, FlairScorer
from modules.fundus_research.linear_probe import PROBE_VERSION, build_scorer
from modules.fundus_research.service import TASK, TASK_VERSION, ResearchResult, check_attachment, score_photos


def _jsonl(path: Path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def _resolve_task_version(task: str, scorer_mode: str) -> str:
    if task == TASK:
        return PROBE_VERSION if scorer_mode == "linear_probe" else TASK_VERSION
    if scorer_mode == "linear_probe":
        raise ValueError(f"任务 {task} 尚无线性分类器权重，请使用 --scorer prompt")
    return PROMPT_TASKS[task].version


def _build_batch_scorer(assets: Path, task: str, scorer_mode: str):
    if task == TASK:
        flair = FlairScorer(assets)
        return build_scorer(flair) if scorer_mode == "linear_probe" else flair
    spec = PROMPT_TASKS[task]
    flair = FlairScorer(assets, extra_prompts=spec.prompts)

    def score_prompt(images):
        logits = flair.logits(flair.image_features(images))
        return (logits[:, -1] - logits[:, -2]).tolist()

    return score_prompt


def _model_output(result: ResearchResult, threshold: float | None) -> dict:
    version_tag = (
        f"FLAIR-probe@{MODEL_REVISION}" if result.task_version == PROBE_VERSION
        else f"FLAIR@{MODEL_REVISION}"
    )
    return {
        **asdict(result), "model_version": version_tag, "threshold": threshold,
        "threshold_version": None if threshold is None else f"{result.task_version}:ge:{threshold.hex()}",
    }


def _emit(row: dict) -> None:
    print(json.dumps(row, ensure_ascii=True, allow_nan=False))


def _score_dataset(args, score, *, task: str, task_version: str) -> int:
    manifest = validate_manifest(
        (Sample(**{**row, "task": row.get("task", task)}) for row in _jsonl(args.manifest)),
        image_only=args.image_only,
        expected_task=task,
    )
    selected = [sample for sample in manifest.values() if sample.split == args.split]
    if not selected:
        raise ValueError("指定的数据分组无样本")
    root = args.manifest.resolve().parent
    failed = False
    for offset in range(0, len(selected), args.batch_size):
        batch = selected[offset:offset + args.batch_size]
        inputs = []
        for sample in batch:
            path = (root / sample.path).resolve()
            if not sample.path or not path.is_relative_to(root):
                raise ValueError("照片必须在清单所在目录内")
            with path.open("rb") as file:
                raw = file.read(10 * 1024 * 1024 + 1)
            if len(raw) > 10 * 1024 * 1024 or sha256(raw).hexdigest() != sample.image_sha256:
                raise ValueError("照片内容与清单 SHA-256 不一致或超限")
            if not sample.missing_required_field:
                inputs.append((sample.sample_id, raw))
        scores = {
            result.sample_id: replace(result, task=task, task_version=task_version)
            for result in score_photos(inputs, score, args.threshold)
        }
        for sample in batch:
            if sample.missing_required_field:
                result = ResearchResult(
                    sample.sample_id, "ungradable", "required_field_missing",
                    task=task, task_version=task_version,
                )
            else:
                result = scores[sample.sample_id]
            failed |= result.status == "failed"
            _emit({**_model_output(result, args.threshold), "image_sha256": sample.image_sha256})
    return int(failed)


def _run_queue_command(args) -> None:
    if not args.database.is_file():
        raise ValueError("研究数据库不存在")
    db.DB_PATH = args.database
    if args.command == "worker":
        if not args.assets:
            raise ValueError("需要 --assets 或 FUNDUS_RESEARCH_ASSETS")
        if not isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError("超时时间必须为有限正数")
        worker.work(Path(args.assets).resolve(), args.timeout, once=args.once)
        return
    ref = (args.user, args.session, args.attachment)
    if args.command == "status":
        _emit(jobs.status(*ref, task=args.task))
    else:
        _emit(jobs.submit(*ref, retry=args.retry, missing_required_field=args.missing_required_field, task=args.task))


def main() -> int:
    all_tasks = (TASK, *PROMPT_TASKS)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    database = argparse.ArgumentParser(add_help=False)
    database.add_argument("--database", type=Path, required=True)
    attachment_ref = argparse.ArgumentParser(add_help=False, parents=[database])
    attachment_ref.add_argument("--user", required=True)
    attachment_ref.add_argument("--session", required=True)
    attachment_ref.add_argument("--attachment", required=True)
    submit = commands.add_parser("submit", parents=[attachment_ref])
    action = submit.add_mutually_exclusive_group()
    action.add_argument("--retry", action="store_true")
    action.add_argument("--missing-required-field", action="store_true")
    status = commands.add_parser("status", parents=[attachment_ref])
    for command in (submit, status):
        command.add_argument("--task", choices=all_tasks, default=TASK)
    run_worker = commands.add_parser("worker", parents=[database])
    run_worker.add_argument("--assets", default=config.FUNDUS_RESEARCH_ASSETS)
    run_worker.add_argument("--timeout", type=float, default=60)
    run_worker.add_argument("--once", action="store_true")
    local = argparse.ArgumentParser(add_help=False)
    local.add_argument("--assets", type=Path, required=True)
    local.add_argument("--threshold", type=float)
    local.add_argument("--task", choices=all_tasks, default=TASK)
    local.add_argument("--scorer", choices=["prompt", "linear_probe"], default="prompt")
    attach = commands.add_parser("attachment", parents=[local, attachment_ref])
    attach.add_argument("--missing-required-field", action="store_true")
    dataset = commands.add_parser("dataset", parents=[local])
    dataset.add_argument("--manifest", type=Path, required=True)
    dataset.add_argument("--split", choices=["development", "validation", "test"], required=True)
    dataset.add_argument("--batch-size", type=int, choices=range(1, 9), default=1)
    dataset.add_argument("--image-only", action="store_true")
    validation = commands.add_parser("calibrate")
    validation.add_argument("--manifest", type=Path, required=True)
    validation.add_argument("--predictions", type=Path, required=True)
    validation.add_argument("--target-sensitivity", type=float, required=True)
    validation.add_argument("--task", choices=all_tasks)
    compare = commands.add_parser("evaluate")
    compare.add_argument("--manifest", type=Path, required=True)
    compare.add_argument("--split", choices=["validation", "test"], required=True)
    compare.add_argument("--predictions", type=Path, required=True)
    compare.add_argument("--threshold", type=float, required=True)
    compare.add_argument("--low-threshold", type=float)
    compare.add_argument("--task", choices=all_tasks)
    compare.add_argument("--image-only", action="store_true")
    compare.add_argument("--comparison", type=Path)
    compare.add_argument("--comparison-threshold", type=float)
    multi = commands.add_parser("multi-evaluate")
    multi.add_argument("--spec", type=Path, required=True,
                       help="JSON mapping each task to {manifest, predictions, threshold}")
    multi.add_argument("--split", choices=["validation", "test"], default="test")
    multi.add_argument("--image-only", action="store_true")
    args = parser.parse_args()
    if getattr(args, "threshold", None) is not None and not isfinite(args.threshold):
        parser.error("阈值必须为有限值")
    if getattr(args, "low_threshold", None) is not None and not isfinite(args.low_threshold):
        parser.error("下界阈值必须为有限值")
    scorer = None
    cold_start = None

    def score(images):
        nonlocal scorer, cold_start
        if scorer is None:
            from torch import set_num_threads

            set_num_threads(4)
            started = perf_counter()
            scorer = _build_batch_scorer(args.assets, args.task, args.scorer)
            cold_start = perf_counter() - started
        return scorer(images)

    try:
        if args.command in {"submit", "status", "worker"}:
            _run_queue_command(args)
            return 0
        if args.command == "attachment":
            if not args.database.is_file():
                raise ValueError("研究数据库不存在")
            db.DB_PATH = args.database
            task_version = _resolve_task_version(args.task, args.scorer)
            raw_result = check_attachment(args.user, args.session, args.attachment, score,
                                          threshold=args.threshold, missing_required_field=args.missing_required_field)
            result = replace(raw_result, task=args.task, task_version=task_version)
            _emit({**_model_output(result, args.threshold), "model_load_seconds": cold_start})
            return int(result.status == "failed")
        if args.command == "dataset":
            task_version = _resolve_task_version(args.task, args.scorer)
            return _score_dataset(args, score, task=args.task, task_version=task_version)
        if args.command == "calibrate":
            manifest = validate_manifest(
                (Sample(**row) for row in _jsonl(args.manifest)),
                expected_task=args.task,
            )
            _emit(calibrate(manifest, _jsonl(args.predictions),
                            target_sensitivity=args.target_sensitivity, task=args.task))
            return 0
        if args.command == "multi-evaluate":
            spec = json.loads(args.spec.read_text(encoding="utf-8"))
            base_dir = args.spec.resolve().parent
            samples_by_task = {}
            preds_by_task = {}
            thresholds = {}
            for task_id, entry in spec.items():
                manifest_path = (base_dir / entry["manifest"]).resolve()
                pred_path = (base_dir / entry["predictions"]).resolve()
                samples_by_task[task_id] = validate_manifest(
                    (Sample(**{**row, "task": row.get("task", task_id)}) for row in _jsonl(manifest_path)),
                    image_only=args.image_only,
                    expected_task=task_id,
                )
                preds_by_task[task_id] = list(_jsonl(pred_path))
                thresholds[task_id] = float(entry["threshold"])
            _emit(evaluate_multi_task_false_alarm(
                samples_by_task, preds_by_task, thresholds, split=args.split,
            ))
            return 0
        else:
            if bool(args.comparison) != (args.comparison_threshold is not None):
                raise ValueError("对照结果和对照阈值须一起提供")
            manifest = validate_manifest(
                (Sample(**row) for row in _jsonl(args.manifest)),
                image_only=args.image_only,
                expected_task=args.task,
            )
            report = {"primary": evaluate(
                manifest, _jsonl(args.predictions),
                split=args.split, threshold=args.threshold,
                low_threshold=args.low_threshold, task=args.task,
            )}
            if args.comparison:
                report["comparison"] = evaluate(
                    manifest, _jsonl(args.comparison),
                    split=args.split, threshold=args.comparison_threshold,
                    task=args.task,
                )
            _emit(report)
    except ApplicationError as error:
        parser.exit(2, f"{error.status_code}: {error.detail}\n")
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"研究输入无效: {error}\n")
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
