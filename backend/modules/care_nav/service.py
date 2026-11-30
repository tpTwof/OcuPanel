"""就医导航编排：只做院区事实的读取与纠错受理。

不读取患者档案/问询/定位；不返回分级、时限、去向、评分或距离。
"""

from __future__ import annotations

import threading
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone

from core import db
from core.exceptions import ApplicationError

from . import repository
from .schemas import (
    Accessibility, CampusDetail, CampusSearch, CampusSummary, Cities, CityCount,
    Correction, FactField, OfficialLink, Phone,
)

SOURCE_LABEL = "各院区官网与官微公告"
RULE_VERSION = "nav-2026-11-28"
SEARCH_NOTICE = "院区名称相近，请对照预约信息中的院区全称与地址选择。"
DISCLAIMER = "预约是否成功以医院官方渠道为准。"
EMERGENCY_NOTE = "出现急症信号请直接使用首页急症入口。"
CORRECTION_NOTICE = "纠错记录只含院所字段与公开来源，不记录姓名、联系方式或问诊内容。"
DETAIL_NOTICE = "待复核或缺项字段不展示具体事实值，可通过已核实的医院总机核实。"

_RATE_WINDOW = 3600
_RATE_MAX = 20
_submissions: dict[str, deque[float]] = defaultdict(deque)
_rate_lock = threading.Lock()

_ZONE = timezone(timedelta(hours=8))


def iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, _ZONE).isoformat(timespec="seconds")


def _effective_state(state: str, valid_until: str | None, today: date) -> str:
    if state == "verified" and valid_until and date.fromisoformat(valid_until) < today:
        return "expired"
    return state


def _visible(value: str | None, state: str) -> str | None:
    """非核实状态一律撤下事实值，绝不能继续展示为「已核实」。"""
    return value if state == "verified" else None


def cities() -> Cities:
    rows = repository.list_cities()
    version = repository.data_version()
    return Cities(
        cities=[CityCount(city=row["city"], hospital_count=row["hospital_count"]) for row in rows],
        source_label=SOURCE_LABEL,
        updated_at=iso(version["updated_at"]) if version and version["updated_at"] else iso(db.now()),
        rule_version=RULE_VERSION,
    )


def search(city: str, q: str | None, limit: int, offset: int) -> CampusSearch:
    if city not in {row["city"] for row in repository.list_cities()}:
        raise ApplicationError(422, "城市不在覆盖范围")
    rows, total = repository.search_campuses(city, q, limit, offset)
    today = date.today()
    items = []
    for row in rows:
        state = _effective_state(row["verification_state"] or "pending_review", None, today)
        summary_state = "pending_review" if state == "expired" else state
        if summary_state not in {"verified", "pending_review", "withdrawn"}:
            summary_state = "pending_review"
        items.append(CampusSummary(
            campus_id=row["campus_id"], hospital_name=row["hospital_name"],
            campus_name=row["campus_name"], city=row["city"],
            address=_visible(row["address"], summary_state),
            verification_state=summary_state,
        ))
    return CampusSearch(
        items=items, total=total, updated_at=iso(db.now()), notice=SEARCH_NOTICE,
    )


def detail(campus_id: str) -> CampusDetail:
    campus = repository.get_campus(campus_id)
    if campus is None or campus["status"] != "active":
        raise ApplicationError(404, "院区不存在")
    today = date.today()
    fields = []
    for row in repository.list_fields(campus_id):
        state = _effective_state(row["verification_state"], row["valid_until"], today)
        fields.append(FactField(
            key=row["field_key"], label=row["label"],
            value=_visible(row["value"], state),
            source_label=row["source_label"], verified_at=row["verified_at"],
            valid_until=row["valid_until"], verification_state=state,
            pending_text=row["pending_text"] if state != "verified" else None,
        ))
    links = []
    for row in repository.list_links(campus_id):
        state = _effective_state(row["verification_state"], row["valid_until"], today)
        links.append(OfficialLink(
            label=row["label"], link_kind=row["link_kind"], target_org=row["target_org"],
            url=row["url"], applies_to=row["applies_to"], verified_at=row["verified_at"],
            valid_until=row["valid_until"], verification_state=state,
        ))
    phones = []
    for row in repository.list_phones(campus_id):
        state = row["verification_state"]
        phones.append(Phone(
            label=row["label"], phone_kind=row["phone_kind"],
            number=_visible(row["number"], state), source_label=row["source_label"],
            verification_state=state,
        ))
    accessibility = []
    for row in repository.list_accessibility(campus_id):
        accessibility.append(Accessibility(
            label=row["label"], detail=_visible(row["detail"], row["verification_state"]),
            source_label=row["source_label"], verification_state=row["verification_state"],
        ))
    return CampusDetail(
        campus_id=campus_id, hospital_name=campus["hospital_name"],
        campus_name=campus["campus_name"], city=campus["city"], status="active",
        fields=fields, official_links=links, phones=phones, accessibility=accessibility,
        maintainer_label=campus["maintainer_label"], review_due_at=campus["review_due_at"],
        data_updated_at=iso(campus["data_updated_at"]), disclaimer=DISCLAIMER,
        emergency_note=EMERGENCY_NOTE, notice=DETAIL_NOTICE,
    )


def _check_rate(client: str) -> None:
    now = db.now()
    with _rate_lock:
        times = _submissions[client]
        while times and now - times[0] >= _RATE_WINDOW:
            times.popleft()
        if len(times) >= _RATE_MAX:
            raise ApplicationError(429, "提交过于频繁，请稍后再试")
        times.append(now)


def submit_correction(
    campus_id: str, field_key: str, suggested_text: str,
    source_url: str | None, client: str,
) -> Correction:
    campus = repository.get_campus(campus_id)
    if campus is None or campus["status"] != "active":
        raise ApplicationError(404, "院区不存在")
    if field_key not in repository.field_keys(campus_id):
        raise ApplicationError(422, "字段标识不属于该院区")
    _check_rate(client)
    accepted = db.now()
    correction_id = db.new_id()[:16]
    review_due = (datetime.fromtimestamp(accepted, _ZONE).date() + timedelta(days=3)).isoformat()
    # 只记录待核实内容，不写入任何公开值，也不携带患者身份。
    repository.insert_correction(
        correction_id, campus_id, field_key, suggested_text, source_url, accepted, review_due,
    )
    return Correction(
        correction_id=correction_id, campus_id=campus_id, field_key=field_key,
        state="submitted", accepted_at=iso(accepted), review_due_at=review_due,
        notice=CORRECTION_NOTICE,
    )
