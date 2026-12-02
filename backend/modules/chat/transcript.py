"""在 token 预算内选择同会话的历史原话和摘录。

预算按 token 估算（`budget.estimate_tokens`），不再用字符数：模型窗口以 token 计，
字符数在中文和英文混排时差得很远。最近若干轮保留全文，更早的轮次压成按关键词
挑选的摘录；放不下的直接丢弃，由调用方按需记录统计。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from core import config

from .budget import estimate_tokens, fit

# 早期轮次的摘录上限（字符）。只影响被压缩的轮次，不影响最近轮次。
EXCERPT_CHARS = 320
CORRECTION = re.compile(r"更正|纠正|说错|写错|记错|改口|弄反|搞反")


def _terms(text: str) -> set[str]:
    terms = set(re.findall(r"[a-z0-9]+", text.lower()))
    for word in re.findall(r"[\u3400-\u9fff]+", text):
        terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms


def _excerpt(text: str, query: set[str], limit: int) -> str:
    if len(text) <= limit:
        return text
    sentences = list(dict.fromkeys(re.findall(r"[^。！？!?\n]+[。！？!?]*|[。！？!?]+", text)))
    priority = sorted(range(len(sentences)), key=lambda i: (
        bool(CORRECTION.search(sentences[i])), len(_terms(sentences[i]) & query),
    ), reverse=True)
    selected = []
    remaining = limit - len("【历史摘录】")
    for index in priority:
        sentence = sentences[index]
        if not selected and len(sentence) > remaining:
            return text
        if len(sentence) + 1 <= remaining:
            selected.append(index)
            remaining -= len(sentence) + 1
    if not selected:
        return text  # 单个长句保留完整语义，交给总预算决定是否纳入。
    return "【历史摘录】" + "\n".join(sentences[i] for i in sorted(selected))


@dataclass(frozen=True)
class HistoryTurn:
    user: str
    assistant: str


def _turns(messages: list[dict]) -> list[HistoryTurn]:
    """把已保存的问答整理成按时间排序的轮次；失败的轮和资料粘贴不计。"""
    by_id = {message["id"]: message for message in messages}
    turns: list[HistoryTurn] = []
    for reply in messages:
        if reply["role"] != "assistant":
            continue
        user = by_id.get(reply["reply_to"])
        if not user or user["role"] != "user":
            continue
        if user["meta"].get("input", {}).get("material_text"):
            continue
        turns.append(HistoryTurn(user["text"], reply["text"]))
    return turns


def select_history(messages: list[dict], current_text: str = "") -> tuple[list[dict[str, str]], dict[str, int]]:
    """按 token 预算挑选历史，返回 (消息列表, 统计)。

    最近 `CHAT_RECENT_TURNS` 轮保留全文；更早的轮次压成摘录，按"更正优先、与当前
    输入相关优先"排序后尽量填入剩余预算。最近轮次自身超预算时，宁可截断它的助手
    正文，也保留用户原话（不能让模型丢掉刚说过的话）。
    """
    turns = _turns(messages)
    budget = config.CHAT_HISTORY_TOKENS
    recent_start = max(0, len(turns) - config.CHAT_RECENT_TURNS)
    query = _terms(current_text)
    chosen: dict[int, tuple[str, str]] = {}
    remaining = budget
    excerpted = 0
    dropped = 0

    def add(index: int, pair: tuple[str, str], full: bool) -> None:
        nonlocal remaining, excerpted, dropped
        cost = estimate_tokens(pair[0]) + estimate_tokens(pair[1])
        if cost <= remaining:
            chosen[index] = pair
            remaining -= cost
            if not full:
                excerpted += 1
            return
        if full:
            keep = remaining - estimate_tokens(pair[0])
            piece, _ = fit(pair[1], max(0, keep))
            if piece:
                chosen[index] = (pair[0], piece)
                remaining -= estimate_tokens(pair[0]) + estimate_tokens(piece)
                return
        dropped += 1

    for index in range(len(turns) - 1, recent_start - 1, -1):
        add(index, (turns[index].user, turns[index].assistant), True)

    older = sorted(range(recent_start), key=lambda i: (
        bool(CORRECTION.search(turns[i].user)),
        len(query & _terms(turns[i].user + " " + turns[i].assistant)), i,
    ), reverse=True)
    for index in older:
        add(index, (turns[index].user, _excerpt(turns[index].assistant, query, EXCERPT_CHARS)), False)

    stats = {
        "turns_total": len(turns),
        "turns_kept": len(chosen),
        "turns_excerpted": excerpted,
        "turns_dropped": dropped,
        "tokens": sum(estimate_tokens(user) + estimate_tokens(reply)
                      for user, reply in chosen.values()),
        "budget_tokens": budget,
    }
    return _messages([chosen[index] for index in sorted(chosen)]), stats


def history(messages: list[dict], current_text: str = "") -> list[dict[str, str]]:
    """把已保存的问答整理成模型可直接读的多轮消息。"""
    return select_history(messages, current_text)[0]


def _messages(pairs) -> list[dict[str, str]]:
    return [{"role": role, "content": content} for user, assistant in pairs
            for role, content in (("user", user), ("assistant", assistant))]
