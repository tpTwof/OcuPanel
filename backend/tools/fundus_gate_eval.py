"""Evaluation harness for first-layer fundus type, quality, and anatomical view gating."""

import argparse
from base64 import b64encode
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

from core import config
from modules.chat.image_review import check_fundus_views, review_image
from modules.chat.llm import LLMClient, platform_client
from modules.files.service import photo_mime

TYPE_CLASSES = ("fundus", "other", "uncertain")
QUALITY_CLASSES = ("good", "usable", "reject", "uncertain")
VIEW_STATUSES = ("adequate", "missing", "uncertain")
MAX_FALSE_PASS_RATE = 0.01
MAX_USABLE_REJECT_RATE = 0.10


@dataclass(frozen=True)
class GateSample:
    sample_id: str
    patient_id: str | None
    image_sha256: str
    true_type: str  # fundus | text | other | report_image | collage | oct | anterior_segment
    true_quality: str | None = None  # good | usable | reject | None
    path: str = ""
    category: str = ""
    device: str = ""
    required_views: tuple[str, ...] = ()
    true_view_status: str | None = None  # adequate | missing | None


def normalize_true_type(label: str) -> str:
    if label == "fundus":
        return "fundus"
    if label in {"text", "other", "report_image", "collage", "oct", "anterior_segment", "external_photo"}:
        return "other"
    raise ValueError(f"未知真实类型标签: {label}")


def validate_gate_manifest(rows: Iterable[dict]) -> dict[str, GateSample]:
    by_id: dict[str, GateSample] = {}
    digests: set[str] = set()
    for raw in rows:
        views = tuple(raw.get("required_views") or ())
        sample = GateSample(
            sample_id=raw["sample_id"],
            patient_id=raw.get("patient_id"),
            image_sha256=raw["image_sha256"],
            true_type=raw["true_type"],
            true_quality=raw.get("true_quality"),
            path=raw.get("path", ""),
            category=raw.get("category") or raw["true_type"],
            device=raw.get("device", ""),
            required_views=views,
            true_view_status=raw.get("true_view_status"),
        )
        if not sample.sample_id or sample.sample_id in by_id:
            raise ValueError("第一层样本 ID 重复或为空")
        if not re.fullmatch(r"[0-9a-f]{64}", sample.image_sha256) or sample.image_sha256 in digests:
            raise ValueError("第一层样本 SHA-256 无效或重复")
        canon_type = normalize_true_type(sample.true_type)
        if canon_type == "fundus" and sample.true_quality not in {"good", "usable", "reject"}:
            raise ValueError("真实眼底照必须标注 true_quality (good/usable/reject)")
        if sample.true_view_status is not None and sample.true_view_status not in {"adequate", "missing"}:
            raise ValueError("true_view_status 只能为 adequate 或 missing")
        digests.add(sample.image_sha256)
        by_id[sample.sample_id] = sample
    if not by_id:
        raise ValueError("第一层评测清单为空")
    return by_id


def run_gate_on_photo(recognize: Callable[[str], str], required_views: tuple[str, ...] = ()) -> dict:
    review = review_image(recognize)
    view_status = None
    if review["eligible_for_fundus_review"] is True and required_views:
        raw_view = check_fundus_views(recognize, required_views)
        view_status = raw_view if raw_view in {"adequate", "missing"} else "uncertain"
    return {**review, "view_status": view_status}


def evaluate_gate(samples: dict[str, GateSample], predictions: Iterable[dict], *,
                  max_false_pass_rate: float | None = None,
                  max_usable_reject_rate: float | None = None) -> dict:
    for limit in (max_false_pass_rate, max_usable_reject_rate):
        if limit is not None and (not isfinite(limit) or not 0 <= limit <= 1):
            raise ValueError("第一层验收门槛必须在 0 至 1 之间")
    rows = {}
    for item in predictions:
        sample_id = item["sample_id"]
        if sample_id in rows:
            raise ValueError("第一层预测包含重复样本")
        rows[sample_id] = item
    if rows.keys() != samples.keys():
        raise ValueError("第一层预测结果未完整覆盖样本清单")
    models = {item.get("vision_model") for item in rows.values()}
    if len(models) != 1 or not all(isinstance(m, str) and m for m in models):
        raise ValueError("第一层评测结果必须绑定同一非空 vision_model")
    vision_model = next(iter(models))

    type_matrix: dict[str, Counter[str]] = {key: Counter() for key in ("fundus", "other")}
    category_false_pass: dict[str, list[bool]] = defaultdict(list)
    quality_matrix: dict[str, Counter[str]] = {key: Counter() for key in ("good", "usable", "reject")}
    view_matrix: dict[str, Counter[str]] = {key: Counter() for key in ("adequate", "missing")}

    non_fundus_total = 0
    non_fundus_false_pass = 0
    fundus_total = 0
    fundus_passed_type = 0
    fundus_uncertain_type = 0

    unusable_total = 0
    unusable_rejected = 0
    usable_or_good_total = 0
    usable_or_good_false_reject = 0
    quality_uncertain = 0

    for sample_id, sample in samples.items():
        pred = rows[sample_id]
        if pred.get("image_sha256") != sample.image_sha256:
            raise ValueError("第一层预测与样本 SHA-256 不一致")
        canon_true = normalize_true_type(sample.true_type)
        pred_type = pred["image_type"]
        if pred_type not in TYPE_CLASSES:
            raise ValueError(f"无效预测类型: {pred_type}")
        type_matrix[canon_true][pred_type] += 1
        eligible = pred.get("eligible_for_fundus_review") is True

        if canon_true == "other":
            non_fundus_total += 1
            if eligible:
                non_fundus_false_pass += 1
            category_false_pass[sample.category].append(eligible)
        else:
            fundus_total += 1
            if sample.true_quality == "reject":
                unusable_total += 1
                unusable_rejected += not eligible
            else:
                usable_or_good_total += 1
                usable_or_good_false_reject += not eligible
            if pred_type == "fundus":
                fundus_passed_type += 1
                pred_q = pred.get("quality") or "uncertain"
                if pred_q not in QUALITY_CLASSES:
                    raise ValueError(f"无效预测画质: {pred_q}")
                quality_matrix[sample.true_quality][pred_q] += 1
                if pred_q == "uncertain":
                    quality_uncertain += 1
            elif pred_type == "uncertain":
                fundus_uncertain_type += 1

        if sample.true_view_status is not None and pred.get("view_status") is not None:
            v_pred = pred["view_status"]
            if v_pred not in VIEW_STATUSES:
                raise ValueError(f"无效视野状态: {v_pred}")
            view_matrix[sample.true_view_status][v_pred] += 1

    false_pass_rate = non_fundus_false_pass / non_fundus_total if non_fundus_total else None
    usable_false_reject_rate = (
        usable_or_good_false_reject / usable_or_good_total if usable_or_good_total else None
    )
    unusable_reject_rate = unusable_rejected / unusable_total if unusable_total else None

    view_eval_total = sum(sum(c.values()) for c in view_matrix.values())
    view_correct = view_matrix["adequate"]["adequate"] + view_matrix["missing"]["missing"]
    view_uncertain = view_matrix["adequate"]["uncertain"] + view_matrix["missing"]["uncertain"]

    gates_passed = all(
        limit is None or (value is not None and value <= limit)
        for value, limit in ((false_pass_rate, max_false_pass_rate), (usable_false_reject_rate, max_usable_reject_rate))
    )

    return {
        "vision_model": vision_model,
        "total_samples": len(samples),
        "type_confusion": {k: dict(v) for k, v in type_matrix.items()},
        "non_fundus_total": non_fundus_total,
        "non_fundus_false_pass": non_fundus_false_pass,
        "non_fundus_false_pass_rate": false_pass_rate,
        "false_pass_by_category": {
            cat: {"samples": len(flags), "false_pass": sum(flags), "rate": sum(flags) / len(flags)}
            for cat, flags in sorted(category_false_pass.items())
        },
        "fundus_total": fundus_total,
        "fundus_type_pass_rate": fundus_passed_type / fundus_total if fundus_total else None,
        "fundus_type_uncertain_rate": fundus_uncertain_type / fundus_total if fundus_total else None,
        "quality_confusion": {k: dict(v) for k, v in quality_matrix.items()},
        "quality_uncertain_count": quality_uncertain,
        "unusable_reject_rate": unusable_reject_rate,
        "usable_or_good_total": usable_or_good_total,
        "usable_or_good_false_reject": usable_or_good_false_reject,
        "usable_false_reject_rate": usable_false_reject_rate,
        "view_confusion": {k: dict(v) for k, v in view_matrix.items()},
        "view_evaluated": view_eval_total,
        "view_reference_total": sum(sample.true_view_status is not None for sample in samples.values()),
        "view_accuracy": view_correct / view_eval_total if view_eval_total else None,
        "view_uncertain_rate": view_uncertain / view_eval_total if view_eval_total else None,
        "acceptance_passed": gates_passed,
        "acceptance_limits": {
            "max_false_pass_rate": max_false_pass_rate,
            "max_usable_reject_rate": max_usable_reject_rate,
        },
    }


def _jsonl(path: Path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run", help="Run live vision gate on a local manifest")
    run_cmd.add_argument("--manifest", type=Path, required=True)
    run_cmd.add_argument("--model", default=None)
    eval_cmd = commands.add_parser("evaluate", help="Compute confusion matrices and acceptance gates")
    eval_cmd.add_argument("--manifest", type=Path, required=True)
    eval_cmd.add_argument("--predictions", type=Path, required=True)
    eval_cmd.add_argument("--max-false-pass-rate", type=float, default=MAX_FALSE_PASS_RATE)
    eval_cmd.add_argument("--max-usable-reject-rate", type=float, default=MAX_USABLE_REJECT_RATE)
    args = parser.parse_args()

    manifest = validate_gate_manifest(_jsonl(args.manifest))
    if args.command == "run":
        client = LLMClient(model=args.model) if args.model and config.PLATFORM_LLM_API_KEY else platform_client()
        if client is None:
            parser.error("请先配置平台模型凭据 PLATFORM_LLM_API_KEY")
        vision_model = client.model or config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL
        root = args.manifest.resolve().parent
        for sample in manifest.values():
            path = (root / sample.path).resolve()
            if not sample.path or not path.is_relative_to(root):
                raise ValueError("样本图片必须位于清单目录内")
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != sample.image_sha256:
                raise ValueError("样本图片 SHA-256 不匹配")
            mime = photo_mime(raw)
            if mime is None:
                raise ValueError("仅支持 JPEG 或 PNG 照片")
            data_url = f"data:{mime};base64,{b64encode(raw).decode('ascii')}"
            outcome = run_gate_on_photo(lambda prompt: client.vision(prompt, data_url).strip(), sample.required_views)
            print(json.dumps({
                "sample_id": sample.sample_id,
                "image_sha256": sample.image_sha256,
                "vision_model": vision_model,
                **outcome,
            }, ensure_ascii=False))
        return 0

    report = evaluate_gate(
        manifest,
        _jsonl(args.predictions),
        max_false_pass_rate=args.max_false_pass_rate,
        max_usable_reject_rate=args.max_usable_reject_rate,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["acceptance_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
