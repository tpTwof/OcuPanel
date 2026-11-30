import re

from .schemas import ABSENT, ORDERED_EYES, ORDERED_METRICS, Comparison, ComparisonPair, Measurement, Record

NUMERIC = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")


def _normalized(text: str | None) -> str:
    clean = (text or "").strip()
    return "" if clean in ABSENT else clean.casefold()


def _check_match(first: str | None, second: str | None, field: str) -> str | None:
    left, right = _normalized(first), _normalized(second)
    if not left or not right:
        return f"{field}_missing"
    if left != right:
        return f"{field}_mismatch"
    return None


def _pair_reasons(first: Measurement | None, second: Measurement | None, pressure: bool) -> list[str]:
    if first is None or second is None or any(m.raw_value.strip() in ABSENT for m in (first, second)):
        return ["measurement_missing"]
    reasons = []
    if first.source_line is None or second.source_line is None:
        reasons.append("source_line_missing")
    unit_reason = _check_match(first.unit, second.unit, "unit")
    if unit_reason:
        reasons.append(unit_reason)
    if pressure and any(unit and unit not in {"mmhg", "kpa"} for unit in map(_normalized, (first.unit, second.unit))):
        reasons.append("unit_unsupported")
    if any(not NUMERIC.fullmatch(m.raw_value.strip()) for m in (first, second)):
        reasons.append("value_unparsable")
    return reasons


def compare(records: list[Record]) -> Comparison:
    first, second = (record.data for record in records)
    reasons = []
    if first.project != second.project:
        reasons.append("project_mismatch")
    if "other" in (first.project, second.project):
        reasons.append("project_unsupported")
    if first.exam_date is None or second.exam_date is None:
        reasons.append("date_pending")
    elif first.exam_date == second.exam_date:
        reasons.append("same_date")
    if "laterality_conflict" in (first.review, second.review):
        reasons.append("laterality_conflict")
    if "pending" in (first.review, second.review):
        reasons.append("review_pending")

    project = first.project
    if project == second.project and project != "other":
        checks = []
        if project in ("eye_pressure", "axial_length") or any(map(_normalized, (first.method, second.method))):
            checks.append(_check_match(first.method, second.method, "method"))
        if project == "eye_pressure":
            checks.append(_check_match(first.exam_time, second.exam_time, "time"))
        if project == "acuity":
            checks.append(_check_match(first.correction, second.correction, "condition"))
        if project == "refraction":
            checks.append(_check_match(first.cycloplegia, second.cycloplegia, "condition"))
        reasons.extend(reason for reason in checks if reason)
        if not first.measurements and not second.measurements:
            reasons.append("measurements_missing")
    if reasons:
        return Comparison(records=records, reasons=reasons, pairs=[])

    left, right = ({(m.eye, m.metric): m for m in data.measurements} for data in (first, second))
    pairs = []
    for eye in ORDERED_EYES:
        for metric in ORDERED_METRICS:
            key = (eye, metric)
            if key not in left and key not in right:
                continue
            reasons = _pair_reasons(left.get(key), right.get(key), project == "eye_pressure")
            pairs.append(ComparisonPair(eye=eye, metric=metric, comparable=not reasons, reasons=reasons))
    return Comparison(records=records, reasons=[], pairs=pairs)
