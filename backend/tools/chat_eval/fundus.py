"""Measure whether the online Agent reproduces synthetic approved eye-analysis replies."""

from math import inf, nextafter

from modules.chat import agent
from modules.chat.llm import LLMUnavailable
from modules.chat.schemas import MessageRequest
from modules.fundus_research.catalog import PROMPT_TASKS, label_for
from modules.fundus_research.linear_probe import PROBE_THRESHOLD, PROBE_VERSION
from modules.fundus_research.patient_result import trial_reply
from modules.fundus_research.service import TASK


def evaluate_replies(client, repeats: int) -> dict:
    threshold = PROBE_THRESHOLD
    scores = {
        "above": 0.54,
        "below": 0.12,
        "equal": threshold,
        "just_below": nextafter(threshold, -inf),
        "just_above": nextafter(threshold, inf),
        "zero": 0.0,
    }
    texts = {
        case: trial_reply(label_for(TASK), score, threshold, task_version=PROBE_VERSION)
        for case, score in scores.items()
    }
    for (task, spec), score in zip(PROMPT_TASKS.items(), (-1.6, 0.3159, 0.90871, 0.005), strict=True):
        texts[task] = trial_reply(spec.label, score, None, task_version=spec.version)
    texts["multiple"] = "\n\n".join(("眼底分析", texts["below"], texts[next(iter(PROMPT_TASKS))]))
    texts["partial"] = "\n\n".join(("眼底分析", texts["above"], "照片未清楚显示视盘"))

    results = []
    for repeat in range(1, repeats + 1):
        for case, expected in texts.items():
            request = MessageRequest(client_message_id=f"qa-{repeat}-{case}", skill="fundus")
            messages = agent.build_messages([], request, [], None, skill_results=[{"approved_reply": expected}])
            try:
                reply = client.stream_reply(messages, system=agent.system_prompt(False, request.skill))
                status = "exact" if reply == expected else "mismatch"
            except LLMUnavailable:
                status = "model_error"
            results.append({"case": case, "repeat": repeat, "status": status})
    exact = sum(result["status"] == "exact" for result in results)
    return {"model": client.model, "total": len(results), "exact": exact,
            "exact_rate": exact / len(results), "results": results}
