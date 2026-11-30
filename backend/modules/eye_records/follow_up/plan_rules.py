"""已发布的儿童视力规划规则。

与 `modules/chat/chat_rules/safety_rules.py` 同一形态：规则是产品与临床审核的对象，
不是提示词的一部分。模型既不新增规则，也不改规则给出的时间、去向与观察项。

两条硬约定：

1. 模板的随访窗口在 `pending_review=True` 时 `min_days`、`max_days` 必须是
   `None`。此时服务端不得据此算日期，只能输出「按接诊机构安排」。宁可模糊，
   也不生成看起来精确、实际没有来源的日期。
2. 日期只来自两处：医生原文（家长抄录）与已核定规则。原文的解析只认明确写法
   （`半年后`、`3 个月后`、`2027 年 2 月 20 日`），不猜「尽快」「定期」这类表述。

版本约定：改动任何模板、观察项或急症清单，都要同时改对应版本常量。计划会记录
`rule_version` 与 `emergency_rule_version`，便于回溯「这份计划当时依据什么」。
"""

from __future__ import annotations

import calendar
import re
from dataclasses import asdict, dataclass
from datetime import date

PLAN_RULE_VERSION = "2026-12-01"
EMERGENCY_RULE_VERSION = "2026-11-29"

DEFAULT_DATE_NOTE = "按接诊机构安排"
UNDATED_ADVICE_NOTE = "原单未填检查日期，按接诊机构安排"

PLAN_NOTICES: tuple[str, ...] = (
    "AI 生成：依据已发布的规划规则与家长确认的医嘱原文，不构成诊断。",
    "具体复查时间、配镜与治疗由接诊机构决定。",
)


@dataclass(frozen=True)
class Template:
    """一条随访节奏。窗口未核定时两个数值为 None。"""

    key: str
    label: str
    age_min: int
    age_max: int
    trigger: str
    visit_type: str
    min_days: int | None
    max_days: int | None
    pending_review: bool
    source: str

    def as_json(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "applies": {"age_years": [self.age_min, self.age_max], "trigger": self.trigger},
            "window": {
                "min_days": self.min_days,
                "max_days": self.max_days,
                "pending_review": self.pending_review,
            },
            "visit_type": self.visit_type,
        }


# 三条模板都还没拿到地区发布的核定条目，因此窗口留空。补上来源与数值前，
# 计划里只出现「按接诊机构安排」，不会出现具体日期。
TEMPLATES: tuple[Template, ...] = (
    Template(
        key="school_age_annual",
        label="学龄期常规随访",
        age_min=6,
        age_max=18,
        trigger="school_screening",
        visit_type="screening",
        min_days=None,
        max_days=None,
        pending_review=True,
        source="待补：地区发布的儿童青少年近视防控技术规范条目",
    ),
    Template(
        key="preschool_annual",
        label="学龄前常规随访",
        age_min=3,
        age_max=5,
        trigger="screening_or_clinic",
        visit_type="screening",
        min_days=None,
        max_days=None,
        pending_review=True,
        source="待补：学龄前儿童眼保健服务规范条目",
    ),
    Template(
        key="clinic_followup_generic",
        label="门诊定期复查",
        age_min=0,
        age_max=18,
        trigger="clinic_advice_without_date",
        visit_type="eye_clinic",
        min_days=None,
        max_days=None,
        pending_review=True,
        source="待补：接诊机构书面随访要求",
    ),
)

# 家长在这一段可以观察的变化。都是家长能自己看见的现象，不含判断与结论。
WATCH_ITEMS: tuple[dict[str, str], ...] = (
    {"code": "squint_or_tilt", "text": "看远处时眯眼、歪头或凑得很近"},
    {"code": "rub_eyes_often", "text": "频繁揉眼、眨眼或说眼睛累"},
    {"code": "headache_after_reading", "text": "读写后说眼睛酸、头痛"},
    {"code": "cover_one_eye", "text": "看电视时遮住一只眼，或只用一只眼看"},
    {"code": "hold_books_close", "text": "看书、写字时脸贴得很近"},
)

# 急症清单独立成表、独立版本。命中即就医，不经过计划状态，也不依赖模型。
EMERGENCY_SIGNALS: tuple[str, ...] = (
    "突然看不清，或一只眼的视力明显下降",
    "突发眼痛，伴头痛、恶心或呕吐",
    "眼睛被撞到、戳到，或进了化学品、异物",
    "黑眼珠中间发白，或瞳孔区出现白色反光",
    "眼睛突然向内或向外偏斜，看东西重影",
)

# 观察清单逐项回答后的结论。去向与措辞属于规则，前端只负责按答案选一条渲染。
WATCH_VERDICTS: dict[str, str] = {
    "cleared": "每一项都选了「没有」：可以按计划观察，到上面写的窗口再去复查。",
    "reported": "尽快到眼科门诊。",
}

_ISO_DATE = re.compile(r"(20\d{2})-(\d{1,2})-(\d{1,2})")
_CN_DATE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
_CN_NUMERAL = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
# 只认「…后 / 以后 / 之后」的写法。像「一个月内的变化」这种句子不该被当成随访时间。
_DURATION = re.compile(r"(半|一|二|两|三|四|五|六|七|八|九|十|\d{1,2})\s*(天|日|周|个?月|年)\s*(?:之?后|以后)")


def templates() -> dict[str, Template]:
    return {template.key: template for template in TEMPLATES}


def template(key: str) -> Template | None:
    return templates().get(key)


def _add_months(anchor: date, months: int) -> date:
    index = anchor.month - 1 + months
    year = anchor.year + index // 12
    month = index % 12 + 1
    return date(year, month, min(anchor.day, calendar.monthrange(year, month)[1]))


def _quantity(raw: str) -> int | None:
    if raw.isdigit():
        return int(raw)
    return _CN_NUMERAL.get(raw)


def parse_advice_date(quote: str, anchor: date | None) -> date | None:
    """从家长抄录的原文里取一个日期；取不到就返回 None。

    没有 `anchor`（检查日期或医嘱书写日期）时，相对时间无法落成具体日期，
    一律返回 None，由调用方改成「按接诊机构安排」。
    """
    for pattern in (_ISO_DATE, _CN_DATE):
        match = pattern.search(quote)
        if match:
            year, month, day = (int(part) for part in match.groups())
            try:
                found = date(year, month, day)
            except ValueError:
                continue
            if anchor is None or found >= anchor:
                return found
            return None

    match = _DURATION.search(quote)
    if match is None or anchor is None:
        return None
    raw, unit = match.groups()
    if raw == "半":
        return _add_months(anchor, 6)
    amount = _quantity(raw)
    if amount is None:
        return None
    if unit in ("天", "日"):
        return date.fromordinal(anchor.toordinal() + amount)
    if unit == "周":
        return date.fromordinal(anchor.toordinal() + 7 * amount)
    if unit == "年":
        return _add_months(anchor, 12 * amount)
    return _add_months(anchor, amount)


def watch_items(limit: int = 5) -> list[dict[str, str]]:
    return [dict(item) for item in WATCH_ITEMS[:limit]]


def rule_reference(tpl: Template) -> str:
    return f"rule:{tpl.key}@{PLAN_RULE_VERSION}"


def window_cap(tpl: Template) -> int | None:
    """可改动的窗口上限（天）。未核定或没有数值时返回 None，表示不设上限。"""
    if tpl.pending_review or tpl.max_days is None:
        return None
    return tpl.max_days


def rules_payload() -> dict:
    return {
        "rule_version": PLAN_RULE_VERSION,
        "emergency_rule_version": EMERGENCY_RULE_VERSION,
        "templates": [tpl.as_json() for tpl in TEMPLATES],
        "emergency_signals": list(EMERGENCY_SIGNALS),
        "watch_items": watch_items(),
        "watch_verdicts": dict(WATCH_VERDICTS),
    }


def template_dict(key: str) -> dict:
    tpl = template(key)
    if tpl is None:
        raise KeyError(key)
    return asdict(tpl)


@dataclass(frozen=True)
class Advice:
    """一条家长抄录的医嘱。`anchor` 是能落成日期的参照点。"""

    exam_id: str
    quote: str
    source: str
    anchor: date | None


def _visit_type(advice: Advice) -> str:
    if "视光" in advice.quote:
        return "optometry"
    if advice.source == "school":
        return "screening"
    return "eye_clinic"


def _draft(
    *,
    due_start: date | None,
    due_end: date | None,
    note: str | None,
    visit_type: str,
    basis_kind: str,
    basis_ref: str,
    exam_ids: list[str],
) -> dict:
    return {
        "due_start": due_start,
        "due_end": due_end,
        "date_note": note,
        "visit_type": visit_type,
        "bring": [{"kind": "exam", "exam_id": exam_id} for exam_id in exam_ids[:5]],
        "ask": [],
        "watch": watch_items(),
        "basis_kind": basis_kind,
        "basis_ref": basis_ref,
    }


def build_milestones(
    advices: list[Advice], template_key: str, exam_ids: list[str], today: date,
) -> tuple[list[dict], bool]:
    """把医嘱与模板落成 1–6 个随访节点。

    返回 `(节点草稿, 是否冲突)`。冲突指同一天的两份材料给出不同的随访日期，
    此时调用方应拒绝创建，让家长先核对原件，而不是替家长挑一个。
    """
    tpl = template(template_key)
    if tpl is None:
        raise KeyError(template_key)

    grouped: dict[date, set[date]] = {}
    for advice in advices:
        due = parse_advice_date(advice.quote, advice.anchor)
        if due is not None and advice.anchor is not None:
            grouped.setdefault(advice.anchor, set()).add(due)
    if any(len(dates) > 1 for dates in grouped.values()):
        return [], True

    drafts: list[dict] = []
    seen: set[date] = set()
    for advice in advices:
        due = parse_advice_date(advice.quote, advice.anchor)
        if due is None or due in seen:
            continue
        seen.add(due)
        drafts.append(
            _draft(
                due_start=due,
                due_end=due,
                note=None,
                visit_type=_visit_type(advice),
                basis_kind="advice",
                basis_ref=f"advice:{advice.exam_id}",
                exam_ids=exam_ids,
            )
        )
    drafts.sort(key=lambda item: item["due_start"])

    if not drafts:
        # 规则窗口只有核定过才会落成日期；未核定时留空，页面显示「按接诊机构安排」。
        if tpl.pending_review or tpl.min_days is None or tpl.max_days is None:
            start = end = None
            note = UNDATED_ADVICE_NOTE if any(item.anchor is None for item in advices) else DEFAULT_DATE_NOTE
        else:
            start = date.fromordinal(today.toordinal() + tpl.min_days)
            end = date.fromordinal(today.toordinal() + tpl.max_days)
            note = None
        drafts.append(
            _draft(
                due_start=start,
                due_end=end,
                note=note,
                visit_type=tpl.visit_type,
                basis_kind="rule",
                basis_ref=rule_reference(tpl),
                exam_ids=exam_ids,
            )
        )
    return drafts[:6], False
