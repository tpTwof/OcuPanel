"""把患者原话归一成可判定的信号与事实。

这一层只做「读到了什么」，不做「该怎么处置」。分级与放行条件全在 `triage.py`，
好处是同一句话永远得到同一组信号，规则可以单独审查、单独回归。

几条刻意的取舍：

- **否定要按作用域判断。** 「没有闪光」不能变成"打闪光"，「看不清」也不能因为
  句子里有「不」就判成"视力正常"。只认明确的否定词（没有/没/无/未/否认/不伴…）
  和固定否认说法（不痛/不红/无痛…），裸「不」不参与否定。
- **时间和对象要分开记。** 「去年左眼突然模糊过，这次是我妈妈看不清」里，
  前半句是提问者的既往史，后半句是家属的当前主诉；两者不能互相借用。
- **读不懂就当作没读到。** 未识别的表达不会生成"正常"结论，只让分级停在不确
  定的状态并去追问；宁可多问一句，也不替患者把话补全。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from modules.chat.chat_rules.signal_terms import (
    SYMPTOM_TERMS,
    SEVERE_PAIN_TERMS,
    DENIAL_TERMS,
    NEGATION_TOKENS,
    SUDDEN_TERMS,
    HISTORICAL_TERMS,
    CURRENT_TERMS,
    GRADUAL_TERMS,
    ONSET_TIME,
    LATERALITY_TERMS,
    FAMILY_TERMS,
    FIRST_PERSON_TERMS,
    CHILD_TERMS,
    AGE_YEARS,
    PREGNANCY_TERMS,
    RECENT_SURGERY_TERMS,
    ADVISORY_TERMS,
)

SCREEN_KEYS: tuple[str, ...] = ("sudden", "vision_loss", "curtain", "flashes", "pain", "trauma", "laterality")

SCREEN_QUESTIONS: dict[str, str] = {
    "sudden": "现在的这些症状是突然出现的吗？",
    "vision_loss": "现在视力有没有变差，比如看字不清楚？",
    "curtain": "有没有像窗帘或黑布挡住一部分视野的感觉？",
    "flashes": "有没有闪光、闪电感，或者黑点突然变多？",
    "pain": "眼睛有没有明显疼痛或胀痛？",
    "trauma": "有没有化学品入眼、异物扎伤、撞击，或近期做过眼部手术？",
    "laterality": "现在是右眼、左眼，还是两只眼都有？",
}

SCREEN_WHY: dict[str, str] = {
    "sudden": "突然发生往往需要按急症处理，慢慢变化才可以安排门诊。",
    "vision_loss": "视力是否受影响会直接改变就医的紧急程度。",
    "curtain": "视野被遮挡需要排除视网膜脱离等需要立即处理的情况。",
    "flashes": "闪光伴黑点骤增需要尽快散瞳检查视网膜。",
    "pain": "明显疼痛需要区分是否需要当天处理。",
    "trauma": "外伤和术后情况按急症规则处理，不能自行观察。",
    "laterality": "眼别不清时无法判断哪只眼需要检查，也无法对照已有资料。",
}

# 结构化回答的键 → 信号名。回答是患者明确点选的，映射必须与词表同名，
# 否则"选了有"却在规则里对不上号。
ANSWER_SIGNALS: dict[str, str] = {
    "sudden": "sudden_onset",
    "vision_loss": "vision_loss",
    "curtain": "curtain",
    "flashes": "flashes",
    "pain": "eye_pain",
    "trauma": "trauma",
}

# 信号的中文名。行动卡的"依据"要给患者看，不能出现内部英文键。
SIGNAL_LABELS: dict[str, str] = {
    "onset_time": "发作开始时间",
    "vision_loss": "视力下降",
    "visual_distortion": "视物变形",
    "curtain": "视野遮挡",
    "flashes": "闪光",
    "floaters": "黑点或飞蚊",
    "eye_pain": "眼痛",
    "severe_pain": "剧烈眼痛",
    "red_eye": "眼红",
    "photophobia": "怕光",
    "discharge": "分泌物",
    "itch": "眼痒",
    "dryness": "眼干",
    "eyestrain": "眼疲劳",
    "swelling": "肿胀",
    "diplopia": "复视",
    "halos": "虹视",
    "foreign_body": "异物感",
    "blunt_trauma": "眼部撞击",
    "chemical_injury": "化学品入眼",
    "penetrating_injury": "扎伤或穿透",
    "contact_lens": "配戴隐形眼镜",
    "known_glaucoma": "青光眼病史",
    "diabetes": "糖尿病",
    "high_myopia": "高度近视",
    "followup_plan": "复查安排",
    "sudden_onset": "突然出现",
    "gradual_onset": "逐渐出现",
    "trauma": "外伤或术后",
    "child_subject": "儿童",
    "pregnancy": "孕产期",
    "recent_eye_surgery": "近期眼部手术",
    "eye_surgery": "眼部手术史",
    "asks_stop_medication": "询问能否停药",
    "asks_dose_change": "询问剂量调整",
    "asks_diagnosis": "询问是否有病",
    "asks_prior_report": "询问报告内容",
}


def label_for(key: str) -> str:
    return SIGNAL_LABELS.get(key, key)


def join_labels(keys: Iterable[str]) -> str:
    """把信号集合写成患者能读的中文串，未知键保留原样便于发现问题。"""
    return "、".join(label_for(key) for key in sorted(keys))

# 急症短表单的选项 → 对应信号。选项本身由平台规则定义，不经过自由文本解析，
# 这样"我可能有急症"页面在模型和检索都不可用时仍然能给出正确分级。
FLAG_SIGNALS: dict[str, tuple[str, ...]] = {
    "sudden_vision_loss": ("vision_loss", "sudden_onset"),
    "curtain": ("curtain",),
    "floaters_flashes": ("floaters", "flashes"),
    "severe_pain": ("severe_pain",),
    "chemical_injury": ("chemical_injury",),
    "penetrating_injury": ("penetrating_injury",),
    "blunt_trauma": ("blunt_trauma",),
    "post_surgery": ("recent_eye_surgery",),
    "vision_loss": ("vision_loss",),
    "eye_pain": ("eye_pain",),
    "red_eye": ("red_eye",),
    "dryness": ("dryness",),
    "itch": ("itch",),
    "followup_plan": ("followup_plan",),
    # 只置冲突标记，不加症状
    "laterality_conflict": (),
}

FLAG_LABELS: dict[str, str] = {
    "sudden_vision_loss": "突然看不见或视力突然下降",
    "curtain": "视野像被窗帘或黑布挡住",
    "floaters_flashes": "黑点突然变多并伴闪光",
    "severe_pain": "突发剧烈眼痛",
    "chemical_injury": "化学品入眼",
    "penetrating_injury": "眼睛被扎伤或穿透",
    "blunt_trauma": "眼部被撞击",
    "post_surgery": "近期做过眼部手术",
    "vision_loss": "视力下降",
    "eye_pain": "眼睛疼痛",
    "red_eye": "眼睛发红",
    "dryness": "眼睛干涩",
    "itch": "眼睛发痒",
    "followup_plan": "有复查安排",
    "laterality_conflict": "资料眼别不清楚",
}

CLAUSE_SPLIT = re.compile(r"[。；;！!？?\n，,、]+|但(?:是)?|不过|可是|而\s*(?=现在|目前|今天)")


# ---------------------------------------------------------------------------
# 中间结构
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Clause:
    text: str
    start: int
    end: int
    subject: str
    historical: bool
    laterality: str


@dataclass
class Scope:
    """一个对象（本人/家属）在当前时间范围内的信号。"""

    signals: set[str] = field(default_factory=set)
    denials: set[str] = field(default_factory=set)
    laterality: set[str] = field(default_factory=set)


@dataclass
class Extracted:
    """一次问询读出的全部结果。"""

    raw_text: str
    facts: list[dict[str, Any]]
    clauses: list[Clause]
    self_current: Scope
    family_current: Scope
    historical: set[str] = field(default_factory=set)
    primary_subject: str = "self"
    laterality: str = "unknown"
    laterality_conflict: bool = False
    answered: dict[str, str] = field(default_factory=dict)
    low_risk_confirmed: bool = False
    asks: set[str] = field(default_factory=set)
    severe_pain: bool = False

    @property
    def primary(self) -> Scope:
        return self.family_current if self.primary_subject == "family" else self.self_current

    @property
    def signals(self) -> set[str]:
        """本次问询里出现过的全部当前信号。

        本人和家属的当前症状取并集：宁可多提示一次就医，也不因为对象判断失误
        而漏掉一条急症线索。
        """
        return set(self.self_current.signals) | set(self.family_current.signals)

    @property
    def denials(self) -> set[str]:
        """只有"别处也没有报告这项症状"时，否认才成立。"""
        reported = self.signals
        merged = set(self.self_current.denials) | set(self.family_current.denials)
        return {key for key in merged if key not in reported}

    @property
    def active(self) -> set[str]:
        """规则实际比对的信号：报过的症状不会被同一段话里的否认抵消。"""
        return {key for key in self.signals if key not in self.denials}

    @property
    def describes_family(self) -> bool:
        return self.primary_subject == "family"


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _find_terms(text: str, terms: Iterable[str]) -> list[tuple[int, int, str]]:
    hits: list[tuple[int, int, str]] = []
    for term in terms:
        for match in re.finditer(re.escape(term), text):
            hits.append((match.start(), match.end(), term))
    hits.sort()
    return hits


def _negated(text: str, start: int, clause_start: int) -> bool:
    """关键词前面同一分句内是否紧跟否定词。

    只看关键词前 6 个字符：中文的否定通常紧贴名词（「没有闪光」「未见出血」），
    放得太宽会把「没有头晕，但有闪光」里的闪光也判掉。
    """
    window = text[max(clause_start, start - 6):start]
    return any(token in window for token in NEGATION_TOKENS)


def _detect_laterality(text: str) -> str:
    found = []
    for name, terms in LATERALITY_TERMS.items():
        if any(term in text for term in terms):
            found.append(name)
    if "both" in found:
        return "both"
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        # 「右眼…左眼…」同句出现，说明眼别本身就不清，交给冲突检查。
        return "conflict"
    return ""


_SENTENCE_SPLIT = re.compile(r"[。；;！!？?\n]+")
_EYE_CORRECTION = ("说错", "记错", "弄错", "写错", "更正", "其实是", "不是左眼", "不是右眼")
# 只有"资料的说法"和"视觉标记"同时出现，左右眼并存才算冲突；
# 同一份报告分别写左右眼是正常记录，不是矛盾。
DOC_MARKERS = ("图片", "标", "片子", "单子", "照片", "报告单")


def _laterality_conflict(text: str, clauses: list["Clause"]) -> bool:
    """眼别冲突：同句左右眼并存并提到资料，或单个分句里就有左右眼。"""
    if any(clause.laterality == "conflict" for clause in clauses):
        return True
    for sentence in _SENTENCE_SPLIT.split(text or ""):
        right = any(term in sentence for term in LATERALITY_TERMS["right"])
        left = any(term in sentence for term in LATERALITY_TERMS["left"])
        if right and left and any(marker in sentence for marker in DOC_MARKERS):
            return True
    return False


def _split(text: str) -> list[Clause]:
    """按标点切分句，并沿分句传递对象、时间与眼别。"""
    clauses: list[Clause] = []
    subject = "self"
    historical = False
    laterality = ""
    cursor = 0
    for match in list(CLAUSE_SPLIT.finditer(text)) + [None]:
        end = match.start() if match else len(text)
        chunk = text[cursor:end]
        start = cursor
        cursor = (match.end() if match else len(text))
        if not chunk.strip():
            if match and "\n" in match.group():
                if historical:
                    laterality = ""
                historical = False
            continue
        previous_scope = (subject, historical)
        if any(term in chunk for term in FAMILY_TERMS):
            subject = "family"
        elif any(term in chunk for term in FIRST_PERSON_TERMS):
            subject = "self"
        if any(term in chunk for term in CURRENT_TERMS):
            historical = False
        elif any(term in chunk for term in HISTORICAL_TERMS):
            historical = True
        if previous_scope != (subject, historical):
            laterality = ""
        detected = _detect_laterality(chunk)
        if detected:
            laterality = detected
        clauses.append(Clause(chunk.strip(), start, end, subject, historical, laterality))
        # 多轮输入以换行拼接。上一轮的既往时间不能把下一轮的新症状归为既往。
        if match and "\n" in match.group():
            if historical:
                laterality = ""
            historical = False
    return clauses


def _event_time(clause: Clause) -> str:
    if clause.historical:
        for term in HISTORICAL_TERMS:
            if term in clause.text:
                return term
        return "既往"
    for term in SUDDEN_TERMS:
        if term in clause.text:
            return f"{term}（本次）"
    for term in CURRENT_TERMS:
        if term in clause.text:
            return term
    return "unknown"


def _fact(clause: Clause, key: str, value: str, index: int, *,
          source_type: str = "patient_report",
          confirm_status: str = "clear", laterality: str | None = None,
          event_time: str | None = None, subject: str | None = None) -> dict[str, Any]:
    return {
        "key": key,
        "value": value,
        "source_type": source_type,
        "source_ref": f"第{index}句「{clause.text}」（原文第 {clause.start}–{clause.end} 字）",
            "laterality": laterality if laterality is not None else (
                clause.laterality if clause.laterality not in ("", "conflict") else "unknown"
            ),
        "event_time": event_time if event_time is not None else _event_time(clause),
        "confirm_status": confirm_status,
        "subject": subject or clause.subject,
    }


def _symptom_confirm_status(signal: str, laterality: str, historical: bool) -> str:
    """确认状态：眼别未知或既往描述都标成待确认，避免被当成当前已确认事实。"""
    if historical:
        return "needs_confirmation"
    if signal in ("vision_loss", "curtain", "flashes", "floaters", "eye_pain") and laterality == "unknown":
        return "needs_confirmation"
    return "clear"


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def extract(text: str, answers: dict[str, str] | None = None,
            flags: Iterable[str] | None = None) -> Extracted:
    """读取患者原话、结构化回答与急症短表单选项。

    `answers` 的键见 `SCREEN_KEYS`，值为 "yes"/"no"/"unknown"；`flags` 是急症
    短表单的选项（见 `FLAG_SIGNALS`），直接映射成信号，不依赖文本解析。
    """
    raw = (text or "").strip()
    clauses = _split(raw)
    facts: list[dict[str, Any]] = []
    self_scope = Scope()
    family_scope = Scope()
    historical: set[str] = set()
    severe_pain = False

    for index, clause in enumerate(clauses, start=1):
        scope = family_scope if clause.subject == "family" else self_scope
        # 1) 显式否认：先记下来，避免同一分句里的关键词被当成阳性。
        denied_here: dict[str, list[tuple[int, int, str]]] = {}
        for signal, terms in DENIAL_TERMS.items():
            denials = _find_terms(clause.text, terms)
            if denials:
                denied_here[signal] = denials
                if not clause.historical:
                    scope.denials.add(signal)
                facts.append(_fact(clause, signal, "否认", index, confirm_status="clear"))
        # 2) 症状关键词
        for signal, terms in SYMPTOM_TERMS.items():
            hits = _find_terms(clause.text, terms)
            if not hits:
                continue
            positive_hits = [
                hit for hit in hits
                if not any(begin <= hit[0] < end for begin, end, _ in denied_here.get(signal, ()))
                and not _negated(clause.text, hit[0], 0)
            ]
            if not positive_hits:
                if signal not in denied_here:
                    if not clause.historical:
                        scope.denials.add(signal)
                    facts.append(_fact(clause, signal, "否认", index, confirm_status="clear"))
                continue
            if clause.historical:
                historical.add(signal)
            if signal == "eye_pain" and any(term in clause.text for term in SEVERE_PAIN_TERMS):
                severe_pain = True
                if not clause.historical:
                    scope.signals.add("severe_pain")
            if not clause.historical:
                scope.signals.add(signal)
            facts.append(_fact(
                clause, signal, positive_hits[0][2], index,
                confirm_status=_symptom_confirm_status(signal, clause.laterality, clause.historical),
            ))
        # 3) 发病方式与眼别作为独立事实留痕
        if not clause.historical and clause.laterality and clause.laterality != "conflict":
            scope.laterality.add(clause.laterality)
        if not clause.historical:
            onset_time = ONSET_TIME.search(clause.text)
            if onset_time:
                facts.append(_fact(clause, "onset_time", onset_time[0], index, event_time=onset_time[0]))
            if any(term in clause.text for term in SUDDEN_TERMS):
                scope.signals.add("sudden_onset")
                facts.append(_fact(clause, "onset", "突然", index))
            elif any(term in clause.text for term in GRADUAL_TERMS):
                facts.append(_fact(clause, "onset", "逐渐", index))

    # 4) 人群与诉求：它们不放宽任何规则，只会把处置往上抬
    meta: set[str] = set()
    if any(term in raw for term in CHILD_TERMS) or any(
        int(match[1]) < 18 for match in AGE_YEARS.finditer(raw)
    ):
        meta.add("child_subject")
    if any(term in raw for term in PREGNANCY_TERMS):
        meta.add("pregnancy")
    if any(term in raw for term in RECENT_SURGERY_TERMS):
        meta.add("recent_eye_surgery")
    asks: set[str] = set()
    for topic, terms in ADVISORY_TERMS.items():
        if any(term in raw for term in terms):
            asks.add(topic)
    meta |= asks
    self_scope.signals |= meta
    for key in sorted(meta):
        facts.append({
            "key": key,
            "value": "原文提到",
            "source_type": "patient_report",
            "source_ref": f"原文（共 {len(raw)} 字）",
            "laterality": "unknown",
            "event_time": "本次",
            "confirm_status": "clear",
            "subject": "self",
        })

    # 5) 急症短表单选项：直接映射成信号，不经过文本解析
    conflict_from_flags = False
    for flag in flags or []:
        if flag == "laterality_conflict":
            conflict_from_flags = True
            continue
        for signal in FLAG_SIGNALS.get(flag, ()):
            self_scope.signals.add(signal)
        facts.append({
            "key": f"flag:{flag}",
            "value": FLAG_LABELS.get(flag, flag),
            "source_type": "patient_report",
            "source_ref": "急症短表单选项",
            "laterality": "unknown",
            "event_time": "本次",
            "confirm_status": "clear",
            "subject": "self",
        })

    # 6) 结构化回答：这些是患者明确点选的，按当前主诉处理
    answered: dict[str, str] = {}
    for key in SCREEN_KEYS:
        value = (answers or {}).get(key)
        if value not in ("yes", "no", "unknown"):
            continue
        answered[key] = value
        if key == "laterality":
            continue
        fact_key = {
            "sudden": "onset", "trauma": "trauma",
        }.get(key, key)
        value_text = {"yes": "有", "no": "否认", "unknown": "不清楚"}[value]
        facts.append({
            "key": fact_key,
            "value": value_text,
            "source_type": "patient_report",
            "source_ref": "结构化追问选项",
            "laterality": "unknown",
            "event_time": "本次",
            "confirm_status": "clear" if value != "unknown" else "needs_confirmation",
            "subject": "family" if family_scope.signals and not self_scope.signals else "self",
        })

    # 5) 决定主诉对象：谁有当前症状就以谁为准；都没有时按本人处理
    primary_subject = "family" if family_scope.signals and not self_scope.signals else "self"
    primary = family_scope if primary_subject == "family" else self_scope
    if answered:
        for key, value in answered.items():
            signal_name = ANSWER_SIGNALS.get(key)
            if key == "laterality":
                if value in ("right", "left", "both"):
                    primary.laterality.add(value)
            elif value == "yes" and signal_name:
                primary.signals.add(signal_name)
            elif value == "no" and signal_name:
                primary.denials.add(signal_name)

    # 7) 眼别：唯一且明确才算确认；冲突时不合并眼别
    scope = family_scope if primary_subject == "family" else self_scope
    laterality = "unknown"
    correction_conflict = {"right", "left"} <= scope.laterality and any(
        marker in raw for marker in _EYE_CORRECTION
    )
    conflict = conflict_from_flags or correction_conflict or _laterality_conflict(raw, clauses)
    if "both" in scope.laterality:
        laterality = "both"
    elif len(scope.laterality) == 1:
        laterality = next(iter(scope.laterality))
    elif len(scope.laterality) > 1:
        # 提到左右眼各一处（"右眼痛，左眼也痛"）按双眼处理，不是眼别冲突。
        # 真正的冲突来自资料标法与描述不一致，由 `_laterality_conflict` 判定。
        laterality = "both"
    if conflict:
        laterality = "unknown"
    if laterality != "unknown":
        facts.append({
            "key": "laterality",
            "value": laterality,
            "source_type": "patient_report",
            "source_ref": "原文眼别或结构化回答",
            "laterality": laterality,
            "event_time": "本次",
            "confirm_status": "clear",
            "subject": "family" if primary_subject == "family" else "self",
        })

    # 7) 低风险确认：六项危险问题都被明确否认
    required = ("sudden", "vision_loss", "curtain", "flashes", "pain", "trauma")
    low_risk = all(answered.get(key) == "no" for key in required)

    return Extracted(
        raw_text=raw,
        facts=facts,
        clauses=clauses,
        self_current=self_scope,
        family_current=family_scope,
        historical=historical,
        primary_subject=primary_subject,
        laterality=laterality,
        laterality_conflict=conflict,
        answered=answered,
        low_risk_confirmed=low_risk,
        asks=asks,
        severe_pain=severe_pain,
    )


def pending_questions(extracted: Extracted, limit: int = 3) -> list[dict[str, str]]:
    """按优先级列出还没回答、且会改变行动的问题。"""
    questions: list[dict[str, str]] = []
    if limit <= 0:
        return questions
    for key in SCREEN_KEYS:
        if key in extracted.answered:
            continue
        signal = ANSWER_SIGNALS.get(key)
        if signal and signal in extracted.active:
            continue
        if key == "sudden" and any(
            fact["key"] == "onset" and fact["value"] == "逐渐"
            and fact["event_time"] not in ("既往", *HISTORICAL_TERMS)
            for fact in extracted.facts
        ):
            continue
        if key == "laterality" and extracted.laterality != "unknown":
            continue
        questions.append({
            "key": key,
            "question": SCREEN_QUESTIONS[key],
            "why": SCREEN_WHY[key],
        })
        if len(questions) >= limit:
            break
    return questions
