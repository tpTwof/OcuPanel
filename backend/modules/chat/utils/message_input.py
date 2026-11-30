"""解释当前消息、意图和引用追问中的回答。"""

from __future__ import annotations

import re
from typing import Any

from modules.chat.schemas import MessageRequest
from modules.chat.utils import signals

TERM_QUESTION = re.compile(
    r"\s*(?:请问\s*)?(?:报告(?:上|里)的?\s*)?"
    r"(?:解释(?:一下)?\s*(眼压|OCT|视野|视力|青光眼)|"
    r"(眼压|OCT|视野|视力|青光眼)\s*(?:是什么意思|什么意思|是什么|有什么用途|是查什么的))"
    r"[？?。！!\s]*", re.IGNORECASE,
)

EMERGENCY_REQUESTS = {"我有急症", "我可能有急症", "我感觉有急症"}
ADVICE_REQUESTS = {"给出建议", "给我建议", "先给我建议", "我想先看建议"}
GREETINGS = {"你好", "您好", "嗨", "哈喽", "hello", "hi"}
GENERAL_EYE_COMPLAINT = re.compile(
    r"(?:眼睛|眼部|眼周|眼皮|眼球|眼)(?:有点|有些|很)?(?:不舒服|不太舒服|不适|难受|不对劲|有问题)"
)

ACKNOWLEDGMENTS = {"谢谢", "谢谢你", "好的", "好", "知道了", "明白了", "收到"}

QUICK_ANSWERS = {
    "有": "yes", "是": "yes", "是的": "yes",
    "没有": "no", "没有的": "no", "不是": "no",
    "不清楚": "unknown", "不确定": "unknown", "不知道": "unknown", "没注意": "unknown",
}
QUESTION_ANSWERS = {
    "sudden": {"不是突然的": "no", "慢慢出现的": "no", "突然的": "yes"},
    "vision_loss": {"视力没有变化": "no", "视力没变": "no"},
    "curtain": {"没有遮挡": "no"},
    "pain": {"不疼": "no", "不痛": "no"},
}


def _plain_answer(text: str, reference: dict[str, Any] | None) -> dict[str, str]:
    if not reference:
        return {}
    question = reference["meta"].get("chat_question") or {}
    key = question.get("key")
    phrase = text.rstrip("。！!？?，, ")
    answer = QUICK_ANSWERS.get(phrase) or QUESTION_ANSWERS.get(key, {}).get(phrase)
    if answer and key in signals.SCREEN_KEYS and (key != "laterality" or answer == "unknown"):
        return {key: answer}
    return {}


def _message_content(payload: MessageRequest, reference: dict[str, Any] | None
                     ) -> tuple[str | None, bool, str, dict[str, str]]:
    match = TERM_QUESTION.fullmatch(payload.text)
    term = (match[1] or match[2]).lower() if match else None
    phrase = payload.text.rstrip("。！!？? ")
    emergency_request = not payload.flags and phrase in EMERGENCY_REQUESTS
    plain_answer = _plain_answer(payload.text, reference) if not payload.answers else {}
    conversation = phrase.lower() in GREETINGS or phrase in ACKNOWLEDGMENTS or phrase in ADVICE_REQUESTS
    symptom_text = "" if term or emergency_request or plain_answer or conversation else payload.text
    return term, emergency_request, symptom_text, payload.answers or plain_answer

def _answers_text(answers: dict[str, str]) -> str:
    """把追问点选写成一行记录文字，避免会话里只出现"（补充回答）"。"""
    labels = {"sudden": "突然出现", "vision_loss": "视力变差", "curtain": "视野遮挡",
              "flashes": "闪光或黑点增多", "pain": "眼痛", "trauma": "外伤或术后",
              "laterality": "眼别"}
    choices = {"yes": "有", "no": "没有", "unknown": "不清楚"}
    parts = [
        f"{labels.get(key, key)}：{choices.get(value, value)}"
        for key, value in answers.items()
        if value in choices
    ]
    return "回答追问（" + "；".join(parts) + "）" if parts else "（补充回答）"

def _has_assessment_context(extracted: signals.Extracted) -> bool:
    return bool(extracted.facts or extracted.laterality_conflict or GENERAL_EYE_COMPLAINT.search(extracted.raw_text))
