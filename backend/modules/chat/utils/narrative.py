"""兼容接口中的可选解释。模型从固定说明中选择附句，行动始终来自规则。"""

from __future__ import annotations

import json

from modules.chat.models import CareDecision, LEVEL_LABEL

SYSTEM_PROMPT = (
    '你是面向普通人的眼科健康助手。只从给定的补充说明中选择一项。'
    '仅返回 JSON 对象 {"note_id":"给定的 ID"}，不要附加正文、数字、来源或临床判断。'
)

NOTES = {
    "next_step": "先看行动卡上的去向、时限和需要留意的变化。",
    "details": "如果你不确定，可以在追问里标为不清楚，并保留原来的描述。",
    "records": "就诊时可以带上原检查单，并说明症状何时开始、哪只眼不舒服。",
}


def _options(decision: CareDecision) -> dict[str, str]:
    optional = "details" if decision.missing else "records"
    return {"next_step": NOTES["next_step"], optional: NOTES[optional]}


def verify_explanation(text: str, *, decision: CareDecision, max_chars: int) -> str | None:
    """拒绝任意正文及额外字段。只有当前结论允许的固定附句可以被选择。"""
    try:
        data = json.loads(text) if len(text) <= max_chars else None
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or set(data) != {"note_id"}:
        return None
    note_id = data["note_id"]
    note = _options(decision).get(note_id) if isinstance(note_id, str) else None
    if not note:
        return None
    explanation = f"{decision.rationale}{note}"
    return explanation if len(explanation) <= max_chars else None


def explain(
    *,
    decision: CareDecision,
    client,
    max_chars: int,
) -> tuple[str, str, bool]:
    """固定结论先生成。可选选择失败时使用原解释。"""
    if client is None:
        return decision.rationale, "template", True
    prompt = json.dumps({
        "level": LEVEL_LABEL[decision.level],
        "pending_questions": bool(decision.missing),
        "options": _options(decision),
    }, ensure_ascii=False)
    try:
        raw = client.complete(prompt, system=SYSTEM_PROMPT, temperature=0, max_tokens=80)
        verified = verify_explanation(raw, decision=decision, max_chars=max_chars)
    except Exception:
        verified = None
    if verified is None:
        return decision.rationale, "template", True
    return verified, "model", False
