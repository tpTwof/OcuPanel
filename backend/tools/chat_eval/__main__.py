"""Run and compare OcuPanel chat evaluations from the repository root."""

import argparse
import asyncio
import hashlib
import json
import math
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .report import compare, create_review, render


ROOT = Path(__file__).resolve().parents[3]
DATASET = Path(__file__).with_name("cases.json")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                       encoding="utf-8", stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def load_prices(path):
    prices = read(path) if path else {}
    for arm, rate in prices.items():
        if arm not in {"baseline", "candidate"} or not isinstance(rate.get("currency"), str) or not rate["currency"].strip():
            raise ValueError("价格表需按 baseline/candidate 定义非空 currency")
        for key in ("input_per_million", "output_per_million"):
            value = rate.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{arm}.{key} 必须为非负有限数值")
    return prices


async def run_live(args):
    dataset = read(DATASET)
    cases = dataset["cases"]
    if args.only:
        ids = set(args.only.split(","))
        if unknown := ids - {case["id"] for case in cases}:
            raise ValueError(f"未知用例 {', '.join(sorted(unknown))}")
        cases = [case for case in cases if case["id"] in ids]
    if args.repeats < 1:
        raise ValueError("--repeats 至少为 1")
    prices = load_prices(args.prices)
    review_path = args.output.with_suffix(".review.json")
    for path in (args.output, review_path):
        if path.exists():
            raise ValueError(f"输出文件已存在 {path}")

    from . import runner

    config = runner.config
    if not config.PLATFORM_LLM_API_KEY:
        raise ValueError("请先配置平台模型凭据 PLATFORM_LLM_API_KEY")
    arms = {}
    for name in ("baseline", "candidate") if args.arm == "both" else (args.arm,):
        arms[name] = {"name": name,
                      "model": getattr(args, f"{name}_model") or config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL,
                      "rag": getattr(args, f"{name}_rag"), "rates": prices.get(name),
                      "stream_usage": not args.provider_default_usage}
    run_id = uuid4().hex
    revision = {"commit": git("rev-parse", "HEAD"), "working_tree": git("status", "--porcelain")}
    runtime = {"python": platform.python_version(), "platform": platform.platform(),
               "endpoint_host": urlsplit(config.PLATFORM_LLM_BASE_URL or "https://api.openai.com").hostname,
               "timeout_s": config.LLM_TIMEOUT, "sdk_retries": 0, "disable_thinking": config.LLM_DISABLE_THINKING,
               "rag_top_k": config.RAG_TOP_K, "rag_min_score": config.RAG_MIN_SCORE,
               "rag_query_timeout_s": config.RAG_PATIENT_QUERY_TIMEOUT, "rag_vector_model": config.RAG_VECTOR_MODEL,
               "rag_vector_revision": config.RAG_VECTOR_REVISION, "rag_vector_only_gate": config.RAG_PATIENT_VECTOR_ONLY_GATE}
    print(f"Running {len(cases)} cases × {len(arms)} arms × {args.repeats} repeats", flush=True)
    results, warmup = await runner.run(cases, list(arms.values()), args.repeats)
    run = {"protocol": 1, "run_id": run_id, "recorded_at": datetime.now(timezone.utc).isoformat(),
           "dataset_digest": digest({"version": dataset["version"], "cases": cases}),
           "revision": revision, "runtime": runtime, "warmup": warmup,
           "arms": arms, "repeats": args.repeats, "cases": cases, "results": results}
    write(args.output, run)
    write(review_path, create_review(run))
    print(f"Run: {args.output}\nReview: {review_path}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    live = actions.add_parser("run", help="运行真实模型及本地工具")
    live.add_argument("--output", type=Path, required=True)
    live.add_argument("--arm", choices=("both", "baseline", "candidate"), default="both")
    live.add_argument("--repeats", type=int, default=1)
    live.add_argument("--only", help="逗号分隔的用例 ID")
    live.add_argument("--prices", type=Path)
    live.add_argument("--provider-default-usage", action="store_true",
                      help="保留网关默认流式用量设置，适用于拒绝 stream_options 的网关")
    for arm in ("baseline", "candidate"):
        live.add_argument(f"--{arm}-model")
        live.add_argument(f"--{arm}-rag", choices=("bm25", "hybrid"), default="bm25")
    paired = actions.add_parser("compare", help="按用例 ID 和重复编号生成对照报告")
    paired.add_argument("baseline", type=Path)
    paired.add_argument("candidate", type=Path, nargs="?")
    paired.add_argument("--reviews", type=Path, nargs="+", default=[])
    paired.add_argument("--prices", type=Path, help="用保存的 token 用量按价格表重新估算")
    paired.add_argument("--output", type=Path, required=True)
    fundus = actions.add_parser("fundus-replies", help="统计在线 Agent 对合成眼底核准正文的逐字一致率")
    fundus.add_argument("--repeats", type=int, default=1)
    fundus.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "run":
            return asyncio.run(run_live(args))
        if args.action == "fundus-replies":
            if args.repeats < 1 or args.output.exists():
                raise ValueError("重复次数至少为 1，且输出文件必须尚不存在")
            from .runner import config, LLMClient
            from .fundus import evaluate_replies

            if not config.PLATFORM_LLM_API_KEY:
                raise ValueError("请先配置平台模型凭据 PLATFORM_LLM_API_KEY")
            client = LLMClient(model=config.PLATFORM_LLM_MODEL or config.DEFAULT_MODEL, max_retries=0)
            summary = evaluate_replies(client, args.repeats)
            write(args.output, {**summary, "revision": git("rev-parse", "HEAD"),
                                "recorded_at": datetime.now(timezone.utc).isoformat()})
            print(f"逐字一致 {summary['exact']}/{summary['total']}")
            return int(summary["exact"] != summary["total"])
        baseline = read(args.baseline)
        candidate = read(args.candidate) if args.candidate else baseline
        report = compare(baseline, candidate, [read(path) for path in args.reviews], load_prices(args.prices))
        write(args.output, report)
        print(render(report))
        if report["blockers"]:
            return 1
        if report["setup_issues"] or report["paired_tasks"]["scored"] < report["paired_tasks"]["total"]:
            return 2
        return 0
    except (OSError, KeyError, ValueError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
