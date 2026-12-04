"""Offline candidate and reject-option evaluation with a separate scoring holdout."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import nextafter
from pathlib import Path

from modules.fundus_research.flair import MODEL_REVISION, FlairScorer

PACKAGE_DIR = Path(__file__).resolve().parent
STAGES = tuple(
    "A fundus photograph of " + stage
    for stage in (
        "no diabetic retinopathy", "mild diabetic retinopathy", "moderate diabetic retinopathy",
        "severe diabetic retinopathy", "proliferative diabetic retinopathy",
    )
)
METHODS = ("binary_prompt", "five_grade_prompt", "linear_probe")


def digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def order_key(value: str) -> str:
    return digest(("ocupanelfdr-round2|" + value).encode())


def load_manifest(workdir: Path, name: str) -> list[dict]:
    return [json.loads(line) for line in (workdir / name).read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def encode(scorer, workdir: Path, rows: list[dict]):
    import torch

    features = []
    scores = []
    for start in range(0, len(rows), 4):
        images = []
        for row in rows[start:start + 4]:
            data = (workdir / row["path"]).read_bytes()
            if digest(data) != row["image_sha256"]:
                raise ValueError("Source photo hash changed")
            images.append(data)
        feature = scorer.image_features(images)
        logits = scorer.logits(feature)
        binary = logits[:, 1] - logits[:, 0]
        five = logits[:, 4:7].amax(dim=1) - logits[:, 2:4].amax(dim=1)
        features.append(feature.clone())
        scores.extend(zip(binary.tolist(), five.tolist(), strict=True))
    return torch.cat(features).double(), scores


def split_development(deep: list[dict], pilot: list[dict]) -> list[bool]:
    patients = sorted({row["patient_id"] for row in deep}, key=order_key)
    fit_patients = set(patients[:len(patients) * 2 // 3])
    fit_pilot = {
        row["image_sha256"]
        for grade in range(5)
        for row in sorted(
            [item for item in pilot if item["grade"] == grade], key=lambda item: order_key(item["sample_id"]),
        )[:30]
    }
    return [row["patient_id"] in fit_patients for row in deep] + [
        row["image_sha256"] in fit_pilot for row in pilot
    ]


def train_probe(features, rows: list[dict], is_fit: list[bool]):
    import torch

    fit_rows = [row for row, keep in zip(rows, is_fit, strict=True) if keep]
    x = features[is_fit]
    y = torch.tensor([1.0 if row["grade"] >= 2 else -1.0 for row in fit_rows], dtype=x.dtype)
    counts = Counter((row["site"], row["grade"] >= 2) for row in fit_rows)
    weights = torch.tensor(
        [1 / counts[row["site"], row["grade"] >= 2] for row in fit_rows], dtype=x.dtype,
    )
    weights /= weights.sum()
    mean = (weights[:, None] * x).sum(dim=0)
    z = x - mean
    cov = z.T @ (weights[:, None] * z) + 0.02 * torch.eye(z.shape[1], dtype=x.dtype)
    beta = torch.linalg.solve(cov, z.T @ (weights * y))
    intercept = float(weights @ y - mean @ beta)
    return beta, intercept


def outcomes(rows: list[dict], scores: list[float], low: float | None, high: float) -> dict:
    counts: Counter[str] = Counter()
    for row, score in zip(rows, scores, strict=True):
        truth = "target" if row["grade"] >= 2 else "other"
        decision = "flag" if score >= high else "below" if low is not None and score < low else "defer"
        counts[f"{truth}_{decision}"] += 1
    return {f"{truth}_{decision}": counts[f"{truth}_{decision}"]
            for truth in ("target", "other") for decision in ("flag", "below", "defer")}


def candidate(rows: list[dict], scores: list[float], error_divisor: int) -> dict:
    by_site: dict[str, tuple[list[float], list[float]]] = {}
    for row, score in zip(rows, scores, strict=True):
        by_site.setdefault(row["site"], ([], []))[row["grade"] >= 2].append(score)
    high = max(nextafter(sorted(negative, reverse=True)[len(negative) // error_divisor], float("inf"))
               for negative, _ in by_site.values())
    low = min(high, *(sorted(positive)[len(positive) // error_divisor] for _, positive in by_site.values()))
    per_site = {}
    coverages = []
    for site in by_site:
        indices = [i for i, row in enumerate(rows) if row["site"] == site]
        result = outcomes([rows[i] for i in indices], [scores[i] for i in indices], low, high)
        per_site[site] = result
        coverages.append(1 - (result["target_defer"] + result["other_defer"]) / len(indices))
    return {"low": low, "high": high, "min_calibration_coverage": min(coverages), "calibration": per_site}


def score_options(features, text_scores, beta, intercept) -> dict[str, list[float]]:
    binary, five = zip(*text_scores, strict=True)
    return dict(zip(METHODS, (list(binary), list(five), (features @ beta + intercept).tolist()), strict=True))


def main() -> int:
    import torch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("freeze", "test"))
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True,
                        help="Directory containing extracted public manifests and images")
    parser.add_argument("--conservative", action="store_true")
    args = parser.parse_args()

    torch.set_num_threads(4)
    scorer = FlairScorer(args.assets, extra_prompts=STAGES)
    suffix = "-conservative" if args.conservative else ""
    workdir = args.workdir.resolve()
    frozen_path = workdir / f"threshold-round2{suffix}-frozen.json"
    if not frozen_path.exists() and args.phase == "test":
        frozen_path = PACKAGE_DIR / f"threshold-round2{suffix}-frozen.json"

    if args.phase == "freeze":
        deep = load_manifest(workdir, "deepdrid-validation.jsonl")
        pilot = load_manifest(workdir, "fdr26-test-deduplicated.jsonl")
        rows = deep + pilot
        is_fit = split_development(deep, pilot)
        features, text_scores = encode(scorer, workdir, rows)
        beta, intercept = train_probe(features, rows, is_fit)
        options = score_options(features, text_scores, beta, intercept)
        keep = [i for i, fit in enumerate(is_fit) if not fit]
        rules = {
            method: candidate([rows[i] for i in keep], [scores[i] for i in keep], 20 if args.conservative else 10)
            for method, scores in options.items()
        }
        selected = max(METHODS, key=lambda method: rules[method]["min_calibration_coverage"])
        report = {
            "checkpoint": MODEL_REVISION, "stage_prompts": STAGES, "development_images": len(rows),
            "fit_images": sum(is_fit), "calibration_images": len(keep), "candidates": rules,
            "selected": selected, "probe": {"beta": beta.tolist(), "intercept": intercept},
            "development_image_sha256": sorted(row["image_sha256"] for row in rows),
        }
        frozen_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({key: report[key] for key in ("fit_images", "calibration_images", "selected", "candidates")}))
        return 0

    frozen_bytes = frozen_path.read_bytes()
    frozen = json.loads(frozen_bytes)
    if frozen["checkpoint"] != MODEL_REVISION or frozen["stage_prompts"] != list(STAGES):
        raise ValueError("Frozen scoring configuration differs")
    rows = load_manifest(workdir, "fdr26-second-deduplicated.jsonl")
    hashes = {row["image_sha256"] for row in rows}
    if len(rows) != 300 or len(hashes) != len(rows) or hashes.intersection(frozen["development_image_sha256"]):
        raise ValueError("Unexpected holdout cohort or repeated photograph")
    features, text_scores = encode(scorer, workdir, rows)
    options = score_options(
        features, text_scores,
        torch.tensor(frozen["probe"]["beta"], dtype=torch.float64),
        frozen["probe"]["intercept"],
    )
    report = {
        "frozen_sha256": digest(frozen_bytes), "selected": frozen["selected"], "test_images": len(rows),
        "candidates": {
            method: {
                "single_threshold": outcomes(rows, scores, rule["low"], rule["low"]),
                "two_thresholds": outcomes(rows, scores, rule["low"], rule["high"]),
                "positive_only": outcomes(rows, scores, None, rule["high"]),
            }
            for method, scores in options.items() for rule in (frozen["candidates"][method],)
        },
    }
    selected = frozen["selected"]
    rule = frozen["candidates"][selected]
    report["selected_two_thresholds_by_grade"] = {
        str(grade): outcomes(
            [row for row in rows if row["grade"] == grade],
            [score for row, score in zip(rows, options[selected], strict=True) if row["grade"] == grade],
            rule["low"], rule["high"],
        ) for grade in range(5)
    }
    (workdir / f"threshold-round2{suffix}-holdout.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
