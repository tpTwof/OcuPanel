"""在字符预算内选择同会话的历史原话和摘录。"""

import json
import re
from dataclasses import dataclass


HISTORY_CHARS = 12_000
RECENT_TURNS = 2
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
    referenced_question: str

    def user_content(self) -> str:
        if self.referenced_question:
            return json.dumps({"message": self.user, "referenced_question": self.referenced_question}, ensure_ascii=False)
        return self.user


def history(messages: list[dict], current_text: str = "") -> list[dict[str, str]]:
    by_id = {m["id"]: m for m in messages}
    turns = []
    for reply in messages:
        if reply["role"] != "assistant" or (reply["meta"].get("source") != "model_chat"
                                             and reply["kind"] not in {"explanation", "question"}):
            continue
        user = by_id.get(reply["reply_to"])
        if not user or user["role"] != "user":
            continue
        payload = user["meta"].get("input", {})
        if any(payload.get(field) for field in ("material_text", "material_checks", "material_comparison")):
            continue
        reference = by_id.get(user.get("reply_to"))
        question = reference["meta"].get("chat_question") if reference else None
        turns.append(HistoryTurn(user["text"], reply["text"], (question or {}).get("question", "")))

    full_pairs = [(turn.user_content(), turn.assistant) for turn in turns]
    if sum(len(user) + len(reply) for user, reply in full_pairs) <= HISTORY_CHARS:
        return _messages(full_pairs)

    query = _terms(current_text)
    recent_start = max(0, len(turns) - RECENT_TURNS)
    older = sorted(range(recent_start), key=lambda i: (
        bool(CORRECTION.search(turns[i].user)),
        len(query & _terms(turns[i].user + " " + turns[i].assistant + " " + turns[i].referenced_question)), i,
    ), reverse=True)
    remaining = HISTORY_CHARS
    selected = {}
    seen = set()
    for i in [*range(len(turns) - 1, recent_start - 1, -1), *older]:
        turn = turns[i]
        if turn in seen and i < recent_start:
            continue
        user, reply = full_pairs[i]
        pair = (user, _excerpt(reply, query, 320)) if i < recent_start else (user, reply)
        size = sum(map(len, pair))
        if size <= remaining:
            selected[i] = pair
            remaining -= size
            seen.add(turn)
    return _messages([selected[i] for i in sorted(selected)])


def _messages(pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"role": role, "content": content} for user, reply in pairs
            for role, content in (("user", user), ("assistant", reply))]
