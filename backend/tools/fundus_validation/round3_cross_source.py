"""Cross-source evaluation and operating-point diagnostics for the locked FLAIR linear probe."""

import argparse
from bisect import bisect_left
from collections import Counter
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

from modules.fundus_research.evaluation import Sample, evaluate, validate_manifest
from modules.fundus_research.flair import MODEL_REVISION, FlairScorer
from modules.fundus_research.linear_probe import PROBE_THRESHOLD
from modules.fundus_research.service import TASK, UnreadablePhoto

PACKAGE_DIR = Path(__file__).resolve().parent
FROZEN_SHA = "2e2df9aa17ab02e7ae4f3c25317c0306ebe88e23218d14af7a90577ce8600437"
COHORTS = ("deepdrid", "mfiddr", "rahim")


def select_primary(cohort: str, rows: list[dict]) -> list[dict]:
    if cohort == "rahim":
        return rows
    if cohort == "mfiddr":
        return [row for row in rows if row["fold"] == "test" and row["view"] == 1]
    best = {}
    for row in rows:
        if not row["grade_usable"] or row["field_grade"] < 6:
            continue
        key = row["patient_id"], row["eye"]
        order = row["field_grade"], row["clarity"], -row["view"]
        if key not in best or best[key][0] < order:
            best[key] = order, row
    return [row for _, row in best.values()]


def summarize(rows: list[dict], threshold: float = PROBE_THRESHOLD) -> dict:
    samples = validate_manifest(
        (Sample(row["sample_id"], row["patient_id"], "test", row["image_sha256"], row["grade"], "unknown")
         for row in rows),
        image_only=True,
    )
    if not rows:
        raise ValueError("No labeled samples in subset")
    metrics = evaluate(samples, rows, split="test", threshold=threshold)["overall"]
    flagged_positive = metrics["tp"]
    flagged_other = metrics["fp"]
    ci = metrics["specificity_ci95"]
    return {
        "patients": metrics["patients"], "images": metrics["samples"], "scored": metrics["scored"],
        "positive_images": metrics["positives"], "other_images": metrics["samples"] - metrics["positives"],
        "flagged_positive": flagged_positive, "flagged_other": flagged_other,
        "returned_for_review": metrics["samples"] - flagged_positive - flagged_other,
        "positive_flag_ci95_among_scored": metrics["sensitivity_ci95"],
        "other_flag_ci95_among_scored": [1 - ci[1], 1 - ci[0]] if ci else None,
        "ungradable_images": metrics["samples"] - metrics["scored"],
    }


def infer_cohort(scorer, workdir: Path, rows: list[dict], frozen: dict):
    import torch

    beta = torch.tensor(frozen["probe"]["beta"], dtype=torch.float64)
    intercept = frozen["probe"]["intercept"]
    model = f"FLAIR-probe@{MODEL_REVISION}/{FROZEN_SHA}"
    for offset in range(0, len(rows), 4):
        batch = rows[offset:offset + 4]
        raw = []
        for row in batch:
            photo = (workdir / row["path"]).read_bytes()
            if sha256(photo).hexdigest() != row["image_sha256"]:
                raise ValueError("A source image changed after cohort preparation")
            raw.append(photo)

        def score(images):
            return (scorer.image_features(images).double() @ beta + intercept).tolist()

        try:
            scores = score(raw)
        except UnreadablePhoto:
            scores = []
            for photo in raw:
                try:
                    scores.extend(score([photo]))
                except UnreadablePhoto:
                    scores.append(None)
        for row, value in zip(batch, scores, strict=True):
            yield {
                **row, "task": TASK, "model_version": model, "score": value,
                "status": "completed" if value is not None else "ungradable",
            }


def compute_diagnostics(cohorts: dict[str, list[dict]], threshold: float = PROBE_THRESHOLD) -> dict:
    for first, second in combinations(cohorts, 2):
        left = {r["image_sha256"] for r in cohorts[first]}
        right = {r["image_sha256"] for r in cohorts[second]}
        if not left.isdisjoint(right):
            raise ValueError(f"Duplicate image between {first} and {second}")

    def operating_points(rows):
        positives = [row for row in rows if row["grade"] >= 2]
        others = [row for row in rows if row["grade"] < 2]
        high = sorted(row["score"] for row in positives if row["score"] is not None)
        low = sorted(row["score"] for row in others if row["score"] is not None)
        return high, low, len(positives), len(others)

    def flags(scores, cut):
        return len(scores) - bisect_left(scores, cut)

    populations = {
        name: operating_points(select_primary(name, [r for r in cohorts[name] if r["grade"] is not None]))
        for name in ("rahim", "deepdrid")
    }
    thresholds = sorted({score for high, low, _, _ in populations.values() for score in high + low} | {float("inf")})
    result: dict = {}
    for name, (high, low, n_high, n_low) in populations.items():
        feasible = [t for t in thresholds if 10 * flags(low, t) <= n_low]
        best = feasible[0]
        result[name] = {
            "highest_capture_at_no_more_than_10pct_false_flags": [flags(high, best), n_high],
            "false_flags_at_that_point": [flags(low, best), n_low],
        }
    feasible_for_both = [
        t for t in thresholds
        if all(10 * flags(low, t) <= n_low for _, low, _, n_low in populations.values())
    ]
    best_common = feasible_for_both[0]
    result["common_cut"] = {
        name: {"positive": [flags(high, best_common), n_high], "other": [flags(low, best_common), n_low]}
        for name, (high, low, n_high, n_low) in populations.items()
    }
    return result


def verify_committed_artifacts() -> dict:
    """Verify integrity of committed linear probe weights against frozen Round 2 & Round 3 reports."""
    frozen_bytes = (PACKAGE_DIR / "threshold-round2-conservative-frozen.json").read_bytes()
    actual_sha = sha256(frozen_bytes).hexdigest()
    if actual_sha != FROZEN_SHA:
        raise ValueError("threshold-round2-conservative-frozen.json SHA-256 mismatch")
    frozen = json.loads(frozen_bytes)
    prod_weights = json.loads(
        (PACKAGE_DIR.parents[1] / "modules" / "fundus_research" / "flair_linear_probe_weights.json")
        .read_text(encoding="utf-8")
    )
    if (frozen["probe"]["beta"] != prod_weights["beta"]
            or frozen["probe"]["intercept"] != prod_weights["intercept"]
            or frozen["candidates"]["linear_probe"]["high"] != PROBE_THRESHOLD):
        raise ValueError("Production linear probe weights or threshold diverge from frozen Round 2 artifact")
    reports = {}
    for cohort in COHORTS:
        report = json.loads((PACKAGE_DIR / f"cross-{cohort}-report.json").read_text(encoding="utf-8"))
        if report["frozen_sha256"] != FROZEN_SHA or report["threshold"] != PROBE_THRESHOLD:
            raise ValueError(f"Cross-cohort report {cohort} does not match frozen candidate")
        reports[cohort] = report["primary"]
    return {
        "frozen_sha256": actual_sha,
        "checkpoint": frozen["checkpoint"],
        "threshold": PROBE_THRESHOLD,
        "development_images": frozen["development_images"],
        "cohorts": reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("verify", help="Verify committed frozen weights and Round 2/3 reports")
    eval_cmd = sub.add_parser("evaluate", help="Run cross-source evaluation on a prepared cohort")
    eval_cmd.add_argument("cohort", choices=COHORTS)
    eval_cmd.add_argument("--assets", type=Path, required=True)
    eval_cmd.add_argument("--workdir", type=Path, required=True)
    diag_cmd = sub.add_parser("diagnostics", help="Recompute post-hoc threshold diagnostics from score files")
    diag_cmd.add_argument("--workdir", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "verify":
        print(json.dumps(verify_committed_artifacts(), indent=2))
        return 0

    if args.command == "diagnostics":
        workdir = args.workdir.resolve()
        cohorts = {
            name: [json.loads(line) for line in (workdir / f"cross-{name}-scores.jsonl").read_text().splitlines() if line.strip()]
            for name in COHORTS
        }
        print(json.dumps(compute_diagnostics(cohorts), indent=2))
        return 0

    import torch

    workdir = args.workdir.resolve()
    frozen_bytes = (PACKAGE_DIR / "threshold-round2-conservative-frozen.json").read_bytes()
    frozen = json.loads(frozen_bytes)
    if sha256(frozen_bytes).hexdigest() != FROZEN_SHA:
        raise ValueError("Frozen candidate changed")
    source = workdir / f"cross-{args.cohort}.jsonl"
    data = source.read_bytes()
    manifest = [json.loads(line) for line in data.splitlines() if line.strip()]
    names = {row["image_sha256"] for row in manifest}
    if len(names) != len(manifest) or names.intersection(frozen["development_image_sha256"]):
        raise ValueError("An exact overlap with development images remains")
    torch.set_num_threads(4)
    scorer = FlairScorer(args.assets)
    predictions = list(infer_cohort(scorer, workdir, manifest, frozen))
    (workdir / f"cross-{args.cohort}-scores.jsonl").write_text(
        "".join(json.dumps(row, allow_nan=False) + "\n" for row in predictions),
        encoding="utf-8",
    )
    labeled = [row for row in predictions if row["grade"] is not None]
    primary = select_primary(args.cohort, labeled)
    result = {
        "cohort": args.cohort,
        "threshold": PROBE_THRESHOLD,
        "frozen_sha256": FROZEN_SHA,
        "manifest_sha256": sha256(data).hexdigest(),
        "primary": summarize(primary),
    }
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
