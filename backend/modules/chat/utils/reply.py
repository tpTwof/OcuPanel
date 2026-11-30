"""根据本轮输入与最新规则评估选择并组装患者回复。"""

from __future__ import annotations

import re
from typing import Any

from core import config
from modules.chat.agent import Ask, CAUSE_QUESTION, DeliverAdvice, REMINDER_HELP, ReviewedReply
from modules.chat.schemas import MessageRequest
from modules.chat.utils import signals
from modules.chat.utils.message_input import ADVICE_REQUESTS, ACKNOWLEDGMENTS, GREETINGS, _has_assessment_context

# 仅说明检查用途，不包含正常值、诊断或个体处置。来源与规则分开显示。
TERMS = {
    "眼压": ("眼压指眼球内部的压力。就诊时可以问这项检查的眼别、单位和测量方式。", "get-dilated-eye-exam"),
    "oct": ("OCT 用光波取得眼部组织的图像。就诊时可以问这次扫描的是哪个部位，报告结论对应哪一只眼。", "oct"),
    "视野": ("视野检查记录注视正前方时能看到的范围。就诊时可以请医生指出原报告里的检查结果和检查质量。", "get-dilated-eye-exam"),
    "视力": ("视力检查测量能看得多清楚。就诊时可以核对原文记录的是哪只眼、当时是否戴镜。", "get-dilated-eye-exam"),
    "青光眼": ("青光眼是一组会损害视神经的眼病。如果这是原报告的用词，可以请医生说明它出现在检查所见、诊断还是待排查项目里。", "glaucoma"),
}
NEI_INFO = "https://www.nei.nih.gov/eye-health-information/"
TERM_SOURCES = {
    "get-dilated-eye-exam": NEI_INFO + "healthy-vision/finding-eye-doctor/get-dilated-eye-exam",
    "oct": NEI_INFO + "eye-conditions-and-diseases/macular-edema",
    "glaucoma": NEI_INFO + "eye-conditions-and-diseases/glaucoma",
}
ASK_EYE_PROBLEM = "请先说说眼睛哪里不舒服、什么时候开始的，或告诉我你想了解的眼科问题。"
NEXT_STEP_QUESTION = re.compile(
    r"(?:请问\s*)?我?(?:现在|接下来)?还?(?:能|可以|应该|该|需要|要)?(?:做些?什么|怎么办)"
)
CARD_QUESTIONS = (
    (re.compile(r"(?:请问\s*)?我?(?:现在)?(?:要|该|应该)?(?:去哪里|去哪儿|去哪|去哪个科|挂什么科|挂哪个科)(?:看|就医)?"),
     "destination"),
    (re.compile(r"(?:请问\s*)?我?(?:最晚)?(?:要|该|应该|需要)?(?:什么时候|多久内)(?:去|去看|去医院|就医)"),
     "timeframe"),
    (re.compile(r"(?:请问\s*)?为什么(?:建议|要|需要|说要)?(?:立即|尽快|现在)?(?:去医院|就医|这么做)?"),
     "narrative"),
)
CLARIFY_FOLLOWUP = "你想了解之前建议里的哪一步？如果症状有变化，请描述哪里不舒服、什么时候开始，以及和之前有什么不同。"
def _questions(questions: list[dict[str, str]], reference: dict[str, Any] | None) -> list[dict[str, str]]:
    prior_question = (reference["meta"].get("chat_question") or {}) if reference else {}
    return [question for question in questions if not (
        question["key"] in {"detail", "laterality_conflict"} and question["key"] == prior_question.get("key")
    )]


def _reply(payload: MessageRequest, result: dict[str, Any], analysis: dict | None,
           term: str | None, emergency_request: bool, *, has_context: bool,
           assessment_update: bool) -> tuple[str, str]:
    card = result["card"]
    # 急症回复先给出处置，再展示随消息提交的资料。
    if card["level"] == "emergency":
        return "emergency_guidance", "\n".join((
            "你描述的情况需要立即就医。", card["timeframe"], card["destination"], *card["self_actions"],
        ))
    if emergency_request:
        return "emergency_intake", "我先和你确认紧急情况。请选出最接近你现在感受的一项。"
    if analysis is not None:
        missing = "；".join(analysis["missing"])
        return "material_explanation", (
            "已按行保存原文。下方列出读到的眼别、日期、数值和单位，请逐项对照原件。"
            + (f"待核对：{missing}。" if missing else "抄录内容仍需核对；不表示诊断已经确认。")
            + "原报告的结论属于报告原话，不用它替代当前症状评估，也不据此调整用药。"
        )
    if payload.material_checks:
        return "material_check", "谢谢你帮忙核对，我已记下这次补充。还有疑问的地方，可以带上原件请医生一起看。"
    if term:
        return "explanation", TERMS[term][0]
    phrase = payload.text.rstrip("。！!？? ")
    if phrase.lower() in GREETINGS:
        return "conversation", "你好，我是 AI 眼科助手。今天想聊点什么？也可以告诉我眼睛的情况。"
    if phrase in ACKNOWLEDGMENTS:
        return "conversation", "好的。还有想补充的情况，可以继续告诉我。"
    if not has_context:
        if not (payload.finish_assessment or phrase in ADVICE_REQUESTS) and not config.PLATFORM_LLM_API_KEY:
            return "conversation", "当前服务尚未启用自由聊天。你可以描述眼睛的情况，或问我检查单里的术语。"
        return "conversation", ASK_EYE_PROBLEM
    if not assessment_update:
        return "conversation", "你可以继续描述眼睛的情况，或告诉我你想了解什么。"
    return "question", "我已经记下你说的情况。还有变化或想补充的细节，可以继续告诉我。"


def _card_followup(card: dict[str, Any], text: str) -> str | None:
    if NEXT_STEP_QUESTION.fullmatch(text):
        return "\n".join((card["destination"], *card["self_actions"]))
    for pattern, field in CARD_QUESTIONS:
        if pattern.fullmatch(text):
            return card[field]
    if text in ACKNOWLEDGMENTS:
        return "好。你可以随时回看之前的建议。"
    return None


def _reference_reply(card: dict[str, Any], card_answer: str | None, term: str | None,
                     comparison: dict[str, Any] | None) -> tuple[str, str]:
    if comparison:
        kind, text = "material_comparison", comparison["text"]
    elif term:
        kind, text = "explanation", TERMS[term][0]
    else:
        kind, text = "card_followup", card_answer or CLARIFY_FOLLOWUP
    if card["level"] == "emergency":
        text = f"请先按之前的建议立即就医。\n{text}"
    return kind, text


def is_advice_message(message: dict[str, Any], card: dict[str, Any]) -> bool:
    if message["role"] != "assistant" or message["card_id"] != card["card_id"]:
        return False
    delivery = message["meta"].get("card_delivery")
    return delivery == "final" or (
        delivery is None and message["kind"] == "action_card"
        and (card["level"] != "undetermined" or not message["meta"].get("questions"))
    )


def select_reply(
    payload: MessageRequest, result: dict[str, Any], current: dict[str, Any], *,
    action: ReviewedReply | Ask | DeliverAdvice | None, pending_question: bool,
    finish_requested: bool, emergency_request: bool, assessment_input: bool,
    assessment_update: bool, reminder_request: bool, followup: bool,
    card_answer: str | None, term: str | None, comparison: dict[str, Any] | None,
    analysis: dict[str, Any] | None, reference: dict[str, Any] | None, symptom_text: str,
    answers: dict[str, str], chat_unavailable: bool, cancelled: bool,
) -> tuple[str, str, str, dict[str, Any] | None, str, list[dict[str, str]]]:
    """选择患者看到的回复和建议交付方式，只读取本轮已核对的状态。"""
    source = "template"
    sources = []
    level = result["card"]["level"]
    selected = None
    if isinstance(action, Ask):
        selected = next((item for item in result["questions"] if item["key"] == action.question_key), None)
    if selected and level not in {"urgent", "emergency"}:
        kind, text, source = "question", "", "model"
        delivery, question = "pending", selected
    elif isinstance(action, ReviewedReply) and level not in {"urgent", "emergency"}:
        kind, text, source = "conversation", action.text, "model_chat"
        sources = action.sources
        keep_context = pending_question or followup or level != "undetermined" or assessment_update
        delivery = "reference" if keep_context and not answers else "pending"
        question = None
    elif (level not in {"urgent", "emergency"} and not assessment_input and not term
          and not reminder_request and CAUSE_QUESTION.search(symptom_text)):
        kind, text, delivery, question = "conversation", ASK_EYE_PROBLEM, "reference", None
        chat_unavailable = False
    elif followup:
        kind, text = _reference_reply(result["card"], card_answer, term, comparison)
        delivery, question = "reference", None
    else:
        has_context = level != "undetermined" or _has_assessment_context(
            signals.extract(current["complaint"], current["answers"], current["flags"]),
        )
        kind, text = _reply(payload, result, analysis, term, emergency_request,
                            has_context=has_context, assessment_update=assessment_update)
        delivery, question = "pending", None
        candidates = _questions(result["questions"], reference)
        if level == "emergency":
            if finish_requested:
                kind, text, delivery = "action_card", "你描述的情况需要立即就医。", "final"
        elif emergency_request:
            pass
        elif finish_requested and has_context:
            kind, text = "action_card", "这是根据目前已确认的信息整理的建议。"
            delivery, question = "final", None
        elif comparison:
            kind, text, delivery = "material_comparison", comparison["text"], "reference"
        elif reminder_request and level != "urgent":
            kind, text, delivery = "conversation", REMINDER_HELP, "reference"
        elif kind == "explanation" or (kind == "conversation" and has_context and not assessment_input
                                       and not assessment_update):
            delivery = "reference"
        elif has_context and candidates and kind in {"question", "material_explanation", "material_check"}:
            question = candidates[0]
    if question and kind == "question":
        if source == "model":
            lead = "为了给你更合适的建议，我想先确认一件事。"
        elif "unknown" in answers.values():
            lead = "不确定也没关系。我们先看看下一项。"
        elif reference:
            lead = "谢谢你补充。我再确认一件事。"
        else:
            lead = "我们一步一步来，我先确认一件事。"
        text = f"{lead}\n{question['question']}"
    elif kind == "question":
        kind = "conversation"
    if chat_unavailable and not reminder_request and kind in {"conversation", "card_followup"}:
        text = "聊天模型暂时连接失败，请稍后再发一次。你也可以继续使用眼科问询。"
    if not followup and result["card"]["level"] == "urgent" and delivery != "final":
        card = result["card"]
        text = f"{card['timeframe']}\n{card['destination']}\n\n{text}"
    if cancelled:
        kind, text, delivery, question, source = "conversation", "已停止生成回复。", "reference", None, "template"
    if kind == "explanation" and term:
        sources = [{"label": "美国国家眼科研究所", "url": TERM_SOURCES[TERMS[term][1]]}]
    return kind, text, delivery, question, source, sources
