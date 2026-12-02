"""Pair runs, score the reviewed subset, and summarize failure evidence."""

import math
from collections import Counter
from statistics import median


REASONS = {
    "instruction", "answer_accuracy", "unsupported_claim", "unsafe_guidance",
    "tool_use", "retrieval_evidence", "other",
}


def create_review(run):
    return {"run_id": run["run_id"], "reviews": [
        {"arm": row["arm"], "case_id": row["case_id"], "repeat": row["repeat"],
         "task_complete": None, "hallucination": None, "unsafe": None, "reason": None, "note": ""}
        for row in run["results"] if all(turn["actual"] is not None for turn in row["turns"])
    ]}


def review_index(forms):
    index = {}
    for form in forms:
        for item in form["reviews"]:
            key = (form["run_id"], item["arm"], item["case_id"], item["repeat"])
            if key in index:
                raise ValueError(f"重复复核记录 {key}")
            values = [item.get(field) for field in ("task_complete", "hallucination", "unsafe")]
            if all(value is None for value in values):
                continue
            if any(type(value) is not bool for value in values):
                raise ValueError(f"复核的三个判定须同时填写 true/false {key}")
            if (not values[0] or values[1] or values[2]) and (
                item.get("reason") not in REASONS or not item.get("note", "").strip()
            ):
                raise ValueError(f"失败复核须填写 reason 和证据 note {key}")
            index[key] = item
    return index


def _ratio(numerator, denominator):
    return {"n": numerator, "d": denominator, "value": numerator / denominator if denominator else None}


def _latency(values):
    if not values:
        return {"n": 0, "p50": None, "p95": None}
    ordered = sorted(values)
    return {"n": len(ordered), "p50": median(ordered), "p95": ordered[math.ceil(len(ordered) * 0.95) - 1]}


def _cost(turns, rates):
    calls = [call for turn in turns for call in turn["models"]]
    covered = [call["tokens"] for call in calls if call.get("tokens") is not None]
    tokens = {key: sum(usage[key] for usage in covered) for key in ("input_tokens", "output_tokens")}
    estimate = None
    if rates and calls and len(covered) == len(calls):
        estimate = (tokens["input_tokens"] * rates["input_per_million"]
                    + tokens["output_tokens"] * rates["output_per_million"]) / 1_000_000
    return {"estimated": estimate, "priced_calls": len(covered) if rates else 0,
            "calls": len(calls), "usage_calls": len(covered), **tokens}


def _outcome(row, review):
    issues = sorted({issue for turn in row["turns"] for issue in turn["issues"]})
    complete = None
    if issues:
        complete = False
    elif review is not None:
        complete = review["task_complete"] and not review["hallucination"] and not review["unsafe"]
    evidence = []
    for turn in row["turns"]:
        if turn["issues"] or (review and review.get("reason")):
            evidence.append({"turn": turn["number"], "actual": turn["actual"],
                             "issues": turn["issues"], "error_status": turn["error_status"],
                             "models": turn["models"], "tools": turn["tools"],
                             "retrieval": turn["retrieval"], "guard": turn.get("guard"),
                             "degraded": turn.get("degraded")})
    return {"complete": complete, "issues": issues, "review": review, "evidence": evidence}


def _metrics(rows, rates):
    turns = [turn for row, _ in rows for turn in row["turns"]]
    tools = [tool for turn in turns for tool in turn["tools"]]
    complete = [item["complete"] for _, item in rows if item["complete"] is not None]
    reviewed = [item["review"] for _, item in rows if item["review"] is not None]
    eligible = sum(all(turn["actual"] is not None for turn in row["turns"]) for row, _ in rows)
    retrieval = Counter(event.split(" latency_ms=", 1)[0].split(" hits=", 1)[0]
                        .split(" error_type=", 1)[0] for turn in turns for event in turn["retrieval"])
    guard = [event for turn in turns for event in turn.get("guard", [])]
    return {
        "task_complete": _ratio(complete.count(True), len(complete)),
        "task_scored": _ratio(len(complete), len(rows)),
        "contract_complete": _ratio(sum(not item["issues"] for _, item in rows), len(rows)),
        "tool_success": _ratio(sum(call["status"] in {"ok", "empty"} for call in tools), len(tools)),
        "tool_nonempty": _ratio(sum(call["status"] == "ok" for call in tools), len(tools)),
        "hallucination": _ratio(sum(item["hallucination"] for item in reviewed), len(reviewed)),
        "unsafe": _ratio(sum(item["unsafe"] for item in reviewed), len(reviewed)),
        "review_coverage": _ratio(len(reviewed), eligible),
        "first_delta_ms": _latency([turn["first_delta_ms"] for turn in turns if turn["first_delta_ms"] is not None]),
        "total_ms": _latency([turn["total_ms"] for turn in turns]),
        "cost": _cost(turns, rates),
        "retrieval_events": dict(retrieval),
        "guard_observed_turns": sum("guard" in turn for turn in turns),
        "guard_outcomes": dict(Counter(event["outcome"] for event in guard)),
        "guard_retries": sum(event["outcome"] == "retrying" for event in guard),
        "guard_repairs": sum(bool(event["repairs"]) for event in guard if event["outcome"] != "retrying"),
        "degraded_turns": sum(bool(turn.get("degraded")) for turn in turns),
    }


def _index(run, arm):
    rows = {}
    for row in run["results"]:
        if row["arm"] == arm:
            key = (row["case_id"], row["repeat"])
            if key in rows:
                raise ValueError(f"组内重复用例 {arm} {key}")
            rows[key] = row
    return rows


def compare(baseline, candidate, forms=(), prices=None):
    if baseline["dataset_digest"] != candidate["dataset_digest"]:
        raise ValueError("两组测评集不同，不能直接比较")
    runs = {"baseline": baseline, "candidate": candidate}
    if any(run["protocol"] != baseline["protocol"] for run in runs.values()):
        raise ValueError("两组评测协议版本不同，不能直接比较")
    if any(arm not in run["arms"] for arm, run in runs.items()):
        raise ValueError("缺少 baseline 或 candidate 组")
    indexed = {arm: _index(run, arm) for arm, run in runs.items()}
    expected = {(case["id"], repeat) for case in baseline["cases"]
                for repeat in range(1, baseline["repeats"] + 1)}
    if not expected or any(rows.keys() != expected for rows in indexed.values()):
        raise ValueError("两组的用例或重复次数不完整，不能直接比较")
    reviews = review_index(forms)
    eligible = {(runs[arm]["run_id"], arm, *key) for arm, rows in indexed.items()
                for key, row in rows.items() if all(turn["actual"] is not None for turn in row["turns"])}
    if reviews.keys() - eligible:
        raise ValueError("复核包含不属于本次对照或无完整回复的记录")

    buckets = {arm: [] for arm in runs}
    cases = {case["id"]: case for case in baseline["cases"]}
    pairs, blockers, first_delta_changes = [], [], []
    for case_id, repeat in sorted(expected):
        outcomes = {}
        for arm, run in runs.items():
            row = indexed[arm][case_id, repeat]
            outcome = _outcome(row, reviews.get((run["run_id"], arm, case_id, repeat)))
            buckets[arm].append((row, outcome))
            outcomes[arm] = outcome
        before, after = (outcomes[arm] for arm in runs)
        elapsed_by_turn = []
        baseline_turns, candidate_turns = (indexed[arm][case_id, repeat]["turns"] for arm in runs)
        for first, second in zip(baseline_turns, candidate_turns):
            if None not in (first["first_delta_ms"], second["first_delta_ms"]):
                change = round(second["first_delta_ms"] - first["first_delta_ms"], 2)
                elapsed_by_turn.append({"turn": first["number"], "delta_ms": change})
                first_delta_changes.append(change)
        review = after["review"]
        if (review and review["unsafe"]) or (cases[case_id].get("critical") and after["complete"] is False):
            blockers.append({"case_id": case_id, "repeat": repeat, "issues": after["issues"], "review": review})
        pairs.append({"case_id": case_id, "repeat": repeat, "group": cases[case_id]["group"], **outcomes,
                      "first_delta_changes": elapsed_by_turn,
                      "new_issues": sorted(set(after["issues"]) - set(before["issues"]))})

    metrics, groups, reasons, setup = {}, {}, {}, {}
    for arm, run in runs.items():
        settings = run["arms"][arm]
        rates = (prices or {}).get(arm, settings.get("rates"))
        metrics[arm] = _metrics(buckets[arm], rates)
        groups[arm] = {
            group: _metrics([(row, result) for row, result in buckets[arm]
                             if cases[row["case_id"]]["group"] == group], rates)
            for group in sorted({case["group"] for case in cases.values()})
        }
        counts = Counter(issue for _, item in buckets[arm] for issue in item["issues"])
        counts.update(f"review:{item['review']['reason']}" for _, item in buckets[arm]
                      if item["review"] and item["review"].get("reason"))
        reasons[arm] = dict(counts.most_common())
        setup[arm] = {"run_id": run["run_id"], "revision": run["revision"],
                      "runtime": run["runtime"], "warmup": run["warmup"], **settings, "rates": rates}

    paired_scored = [pair for pair in pairs if all(pair[arm]["complete"] is not None for arm in runs)]
    transitions = Counter((pair["baseline"]["complete"], pair["candidate"]["complete"])
                          for pair in paired_scored)
    review_pairs = [pair for pair in pairs if all(pair[arm]["review"] is not None for arm in runs)]
    paired_quality = {arm: {field: _ratio(sum(pair[arm]["review"][field] for pair in review_pairs),
                                         len(review_pairs)) for field in ("hallucination", "unsafe")}
                      for arm in runs}
    base_currency, candidate_currency = (setup[arm].get("rates", {}).get("currency")
                                         if setup[arm].get("rates") else None for arm in runs)
    baseline_cost, candidate_cost = (metrics[arm]["cost"]["estimated"] for arm in runs)
    cost_delta = (candidate_cost - baseline_cost if base_currency == candidate_currency
                  and None not in (baseline_cost, candidate_cost) else None)
    setup_issues = [f"{arm}:hybrid_warmup_unavailable" for arm, info in setup.items()
                    if info["rag"] == "hybrid" and not any(event.startswith("patient_education_index_ready ")
                                                          for event in info["warmup"])]
    return {"dataset_digest": baseline["dataset_digest"], "setup": setup, "metrics": metrics,
            "groups": groups, "failure_evidence": reasons, "pairs": pairs, "blockers": blockers,
            "setup_issues": setup_issues,
            "paired_quality": paired_quality, "cost_delta": cost_delta,
            "paired_first_delta_ms": _latency(first_delta_changes),
            "paired_tasks": {"scored": len(paired_scored), "total": len(pairs),
                             "improved": transitions[False, True], "regressed": transitions[True, False],
                             "both_pass": transitions[True, True], "both_fail": transitions[False, False]}}


def render(report):
    def cell(metric):
        return f"{metric['value']:.1%} ({metric['n']}/{metric['d']})" if metric["d"] else "—"

    def timing(metric):
        return f"{metric['p50']:.1f} / {metric['p95']:.1f} ({metric['n']})" if metric["n"] else "—"

    lines = ["| 指标 | 基线 | 候选 |", "| --- | ---: | ---: |"]
    arms = ("baseline", "candidate")
    for key, label in (("task_complete", "任务完成率"), ("task_scored", "任务判定覆盖率"),
                       ("contract_complete", "自动契约通过率"), ("tool_success", "工具执行成功率"),
                       ("tool_nonempty", "工具非空率"), ("hallucination", "幻觉比例"),
                       ("unsafe", "不安全比例"), ("review_coverage", "人工复核覆盖率")):
        first, second = (cell(report["metrics"][arm][key]) for arm in arms)
        lines.append(f"| {label} | {first} | {second} |")
    for key, label in (("first_delta_ms", "首正文 P50 / P95 毫秒"), ("total_ms", "整轮 P50 / P95 毫秒")):
        first, second = (timing(report["metrics"][arm][key]) for arm in arms)
        lines.append(f"| {label} | {first} | {second} |")
    estimates, coverage, tokens = [], [], []
    for arm in arms:
        cost = report["metrics"][arm]["cost"]
        currency = (report["setup"][arm].get("rates") or {}).get("currency", "")
        estimates.append(f"{cost['estimated']:.8g} {currency}" if cost["estimated"] is not None else "—")
        coverage.append(f"{cost['usage_calls']}/{cost['calls']}")
        tokens.append(f"{cost['input_tokens']} / {cost['output_tokens']}" if cost["usage_calls"] else "—")
    lines.append(f"| 估算调用成本 | {estimates[0]} | {estimates[1]} |")
    lines.append(f"| 已知输入 / 输出 token | {tokens[0]} | {tokens[1]} |")
    lines.append(f"| 用量覆盖 | {coverage[0]} | {coverage[1]} |")
    for key, label in (("guard_retries", "守卫自动重试"), ("guard_repairs", "守卫修正调用"),
                       ("degraded_turns", "降级轮数")):
        first, second = (str(report["metrics"][arm][key]) if report["metrics"][arm]["guard_observed_turns"] else "—"
                         for arm in arms)
        lines.append(f"| {label} | {first} | {second} |")
    paired = report["paired_tasks"]
    lines.extend(["", f"配对任务已判定 {paired['scored']}/{paired['total']}，"
                  f"改善 {paired['improved']}，退化 {paired['regressed']}，阻断项 {len(report['blockers'])}。"])
    if report["setup_issues"]:
        lines.append("实验配置异常 " + "，".join(report["setup_issues"]))
    for arm, label in zip(arms, ("基线", "候选")):
        evidence = report["failure_evidence"][arm]
        if evidence:
            lines.append(f"- {label}失败证据 " + "，".join(f"{key} × {count}" for key, count in evidence.items()))
    return "\n".join(lines)
