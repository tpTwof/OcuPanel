"""检查单文字：只读原文，不改写、不据此下诊断。

首期只接受粘贴的文字（PDF 与 OCR 属于后续经验收的能力）。这里做三件事：

1. 逐行保留原文并标出行号，患者可在行动卡里核对"这句话是从哪来的"；
2. 把能读到的数值、单位、眼别和日期单独列出来，读不到的显式标成缺失；
3. 检查眼别是否与主诉冲突——冲突时不让任何结论建立在"合并后的眼别"上。

原件没写的诊断、用法、频次和复诊日期一律保持空缺，不用推测补全。
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any, Iterable

from modules.chat.utils.signal_terms import LATERALITY_TERMS

# 数值 + 可选单位。单位为空时按"单位缺失"处理，而不是默认成常见单位。
NUMBER = re.compile(r"([+-]?\d+(?:\.\d+)?)(?:\s*([A-Za-z%/‰μµ°]{1,12}))?")
KNOWN_UNITS = {"mmhg", "kpa", "mm", "μm", "µm", "um", "db", "d", "%", "‰", "°",
               "mg", "ml", "mg/ml", "g", "mg/dl", "mmol/l"}
DATE = re.compile(r"(?<!\d)(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})(?:日)?(?!\d)")
# 检查项名称：一行里数值前面的中文/英文片段
LABEL = re.compile(r"([\u4e00-\u9fa5A-Za-z（）()·\-]{2,24})[:：]?\s*[-+]?\d")
SECTION = re.compile(r"^\s*(诊断|检查结论|结论|诊断意见|印象|医嘱|处理意见|复查建议|建议)\s*[:：]")
CONCLUSION_LABELS = {"诊断", "检查结论", "结论", "诊断意见", "印象"}
EYE_PRESSURE = re.compile(r"眼压(?!计)|\bIOP\b", re.IGNORECASE)
METHOD = re.compile(r"非接触式|非接触眼压计|Goldmann|回弹式", re.IGNORECASE)


def _line_laterality(line: str) -> str:
    found = []
    for name, terms in LATERALITY_TERMS.items():
        if any(term in line for term in terms):
            found.append(name)
    for code, name in (("OD", "right"), ("OS", "left"), ("OU", "both")):
        if re.search(rf"\b{code}\b", line, re.IGNORECASE) and name not in found:
            found.append(name)
    if "both" in found:
        return "both"
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        return "conflict"
    return "unknown"


def analyze(text: str, *, patient_laterality: str = "unknown") -> dict[str, Any]:
    """解析粘贴的检查单文字，返回可核对的条目与缺失项。"""
    lines = (text or "").splitlines()
    quotes: list[dict[str, Any]] = []
    document_lateralities: set[str] = set()
    missing: list[str] = []

    for index, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        date = DATE.search(line)
        scan_text = DATE.sub(lambda match: " " * len(match[0]), line)
        section = SECTION.match(line)
        kind = ("conclusion" if section[1] in CONCLUSION_LABELS else "original_order") if section else "measurement"
        numbers = []
        if kind == "measurement":
            for match in NUMBER.finditer(scan_text):
                unit = match[2] or ""
                numbers.append({
                    "value": match[1],
                    "unit": unit if unit.lower() in KNOWN_UNITS else "",
                    "raw_unit": unit,
                    "start_column": match.start(1) + 1,
                    "end_column": match.end(2 if unit else 1),
                })
        laterality = _line_laterality(line)
        if laterality not in ("unknown", "conflict"):
            document_lateralities.add(laterality)
        label = LABEL.search(scan_text)
        metric = "eye_pressure" if EYE_PRESSURE.search(scan_text) and kind == "measurement" else None
        method = METHOD.search(scan_text) if metric else None
        quotes.append({
            "line": index,
            "text": line,
            "label": label.group(1).strip() if label else "",
            "numbers": numbers,
            "laterality": laterality,
            "date": "-".join(date.groups()) if date else "",
            "kind": kind,
            "metric": metric,
            "method": method[0] if method else "",
        })

    for quote in quotes:
        if any(not number["raw_unit"] for number in quote["numbers"]):
            missing.append(f"第 {quote['line']} 行有数值但没有单位，需要核对原件")
        if any(number["raw_unit"] and not number["unit"] for number in quote["numbers"]):
            missing.append(f"第 {quote['line']} 行有无法识别的单位，需要核对原件")
        if quote["laterality"] == "conflict":
            missing.append(f"第 {quote['line']} 行同时出现左右眼，需要核对原件眼别")

    conflict = any(quote["laterality"] == "conflict" for quote in quotes)
    # 患者说的是单眼、资料里只出现另一只眼：这才是"对不上"。
    # 资料同时写了左右眼属于正常的分眼记录，不是冲突。
    if (
        not conflict
        and patient_laterality in ("right", "left")
        and len(document_lateralities) == 1
        and "both" not in document_lateralities
        and patient_laterality not in document_lateralities
    ):
        conflict = True
        line_positions = "、".join(str(quote["line"]) for quote in quotes
                                  if quote["laterality"] in document_lateralities)
        missing.append(f"第 {line_positions} 行的眼别与本次描述对不上，请核对原件")

    if not any(quote["laterality"] not in ("unknown",) for quote in quotes):
        missing.append("资料里没有写明眼别，无法与当前症状对照")

    return {
        "quotes": quotes,
        "document_lateralities": sorted(document_lateralities),
        "conflict": conflict,
        "missing": _dedupe(missing),
        "note": (
            "以上内容按原文逐行保留，只代表读到了这些文字，"
            "不代表平台认可其中的诊断或用法；原件没写的项目保持空缺。"
        ),
    }


def compare_eye_pressure(first: dict[str, Any], second: dict[str, Any]) -> str | None:
    """称述两条已核对的读数。只比较同眼、同方法、同单位的眼压原文。"""
    if first["metric"] != "eye_pressure" or second["metric"] != "eye_pressure":
        return None
    if first["laterality"] not in ("left", "right") or first["laterality"] != second["laterality"]:
        return None
    if not first["method"] or first["method"].casefold() != second["method"].casefold():
        return None
    if len(first["numbers"]) != 1 or len(second["numbers"]) != 1:
        return None
    a, b = first["numbers"][0], second["numbers"][0]
    if a["unit"].casefold() not in ("mmhg", "kpa") or a["unit"].casefold() != b["unit"].casefold():
        return None
    if len(a["value"]) > 12 or len(b["value"]) > 12:
        return None
    try:
        first_date = date(*(int(part) for part in first["date"].split("-")))
        second_date = date(*(int(part) for part in second["date"].split("-")))
    except (TypeError, ValueError):
        return None
    if first_date >= second_date:
        return None
    first_value, second_value = Decimal(a["value"]), Decimal(b["value"])
    if second_value == first_value:
        return "两次原文记录的眼压读数相同。"
    relation = "高于" if second_value > first_value else "低于"
    return f"后一次原文记录的眼压读数{relation}前一次。"


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def to_facts(analysis: dict[str, Any], *, material_id: str) -> list[dict[str, Any]]:
    """把解析结果转成带来源位置的事实，供行动卡"依据"一栏引用。"""
    facts: list[dict[str, Any]] = []
    for quote in analysis.get("quotes", []):
        for index, number in enumerate(quote.get("numbers", []), start=1):
            facts.append({
                "key": "document_value",
                "value": f"{quote['label'] or '数值'} {number['value']}{number['unit']}".strip(),
                "source_type": "document_quote",
                "source_ref": f"资料 {material_id} 第 {quote['line']} 行第 {index} 个数值「{quote['text'][:80]}」",
                "laterality": quote["laterality"] if quote["laterality"] != "conflict" else "unknown",
                "event_time": quote.get("date") or "unknown",
                "confirm_status": "needs_confirmation",
                "subject": "unknown",
            })
        if not quote.get("numbers"):
            facts.append({
                "key": {"conclusion": "document_conclusion", "original_order": "document_order"}
                       .get(quote.get("kind"), "document_line"),
                "value": quote["text"][:200],
                "source_type": "document_quote",
                "source_ref": f"资料 {material_id} 第 {quote['line']} 行",
                "laterality": quote["laterality"] if quote["laterality"] != "conflict" else "unknown",
                "event_time": quote.get("date") or "unknown",
                "confirm_status": "needs_confirmation",
                "subject": "unknown",
            })
    if analysis.get("conflict"):
        facts.append({
            "key": "laterality_conflict",
            "value": "资料眼别与描述不一致",
            "source_type": "document_quote",
            "source_ref": f"资料 {material_id}",
            "laterality": "unknown",
            "event_time": "unknown",
            "confirm_status": "conflict",
            "subject": "unknown",
        })
    return facts
