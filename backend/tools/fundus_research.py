"""Local-only entry point for second-layer fundus research."""

import argparse
import json
from dataclasses import asdict
from hashlib import sha256
from math import isfinite
from pathlib import Path
from time import perf_counter

from core import db
from core.exceptions import ApplicationError
from modules.fundus_research.evaluation import Sample, evaluate, validate_manifest
from modules.fundus_research.flair import MODEL_REVISION, FlairScorer
from modules.fundus_research.service import ResearchResult, check_attachment, score_photos


def _jsonl(path: Path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def _model_output(result: ResearchResult, threshold: float | None) -> dict:
    return {
        **asdict(result), "model_version": f"FLAIR@{MODEL_REVISION}", "threshold": threshold,
        "threshold_version": None if threshold is None else f"{result.task_version}:ge:{threshold.hex()}",
    }


def _emit(row: dict) -> None:
    print(json.dumps(row, ensure_ascii=True, allow_nan=False))


def _score_dataset(args, score) -> int:
    manifest = validate_manifest(Sample(**row) for row in _jsonl(args.manifest))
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
        scores = {result.sample_id: result for result in score_photos(inputs, score, args.threshold)}
        for sample in batch:
            if sample.missing_required_field:
                result = ResearchResult(sample.sample_id, "ungradable", "required_field_missing")
            else:
                result = scores[sample.sample_id]
            failed |= result.status == "failed"
            _emit({**_model_output(result, args.threshold), "image_sha256": sample.image_sha256})
    return int(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    local = argparse.ArgumentParser(add_help=False)
    local.add_argument("--assets", type=Path, required=True)
    local.add_argument("--threshold", type=float)
    attach = commands.add_parser("attachment", parents=[local])
    attach.add_argument("--database", type=Path, required=True)
    attach.add_argument("--user", required=True)
    attach.add_argument("--session", required=True)
    attach.add_argument("--attachment", required=True)
    attach.add_argument("--missing-required-field", action="store_true")
    dataset = commands.add_parser("dataset", parents=[local])
    dataset.add_argument("--manifest", type=Path, required=True)
    dataset.add_argument("--split", choices=["development", "validation", "test"], required=True)
    dataset.add_argument("--batch-size", type=int, choices=range(1, 9), default=1)
    compare = commands.add_parser("evaluate")
    compare.add_argument("--manifest", type=Path, required=True)
    compare.add_argument("--split", choices=["validation", "test"], required=True)
    compare.add_argument("--predictions", type=Path, required=True)
    compare.add_argument("--threshold", type=float, required=True)
    compare.add_argument("--comparison", type=Path)
    compare.add_argument("--comparison-threshold", type=float)
    args = parser.parse_args()
    if args.threshold is not None and not isfinite(args.threshold):
        parser.error("阈值必须为有限值")
    scorer = None
    cold_start = None

    def score(images):
        nonlocal scorer, cold_start
        if scorer is None:
            from torch import set_num_threads

            set_num_threads(4)
            started = perf_counter()
            scorer = FlairScorer(args.assets)
            cold_start = perf_counter() - started
        return scorer(images)

    try:
        if args.command == "attachment":
            if not args.database.is_file():
                raise ValueError("研究数据库不存在")
            db.DB_PATH = args.database
            result = check_attachment(args.user, args.session, args.attachment, score,
                                      threshold=args.threshold, missing_required_field=args.missing_required_field)
            _emit({**_model_output(result, args.threshold), "model_load_seconds": cold_start})
            return int(result.status == "failed")
        if args.command == "dataset":
            return _score_dataset(args, score)
        else:
            if bool(args.comparison) != (args.comparison_threshold is not None):
                raise ValueError("对照结果和对照阈值须一起提供")
            manifest = validate_manifest(Sample(**row) for row in _jsonl(args.manifest))
            report = {"primary": evaluate(manifest, _jsonl(args.predictions),
                                          split=args.split, threshold=args.threshold)}
            if args.comparison:
                report["comparison"] = evaluate(manifest, _jsonl(args.comparison),
                                                split=args.split, threshold=args.comparison_threshold)
            _emit(report)
    except ApplicationError as error:
        parser.exit(2, f"{error.status_code}: {error.detail}\n")
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"研究输入无效: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
