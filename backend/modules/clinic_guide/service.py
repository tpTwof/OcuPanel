"""门诊宣教编排：门店隔离、草稿/发布版分离、撤回恢复、四元组统计。

机构侧只有门店与公开指南内容；患者侧匿名只读，携带失效令牌也不抛 401。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from core import db
from core.exceptions import ApplicationError

from . import repository
from .schemas import (
    Contact, CreateGuide, Guide, GuideItem, PatchGuide, PrintItem, PublicGuide,
    PublicItem, PublishGuide, Stats, StatsItem, VersionItem, VersionList, WithdrawGuide, WithdrawResult,
)

DISCLAIMER = "医院是否预约成功以其官方渠道为准，页面不显示已预约或已接诊。"
EMERGENCY_NOTE = "出现急症信号请直接使用首页急症入口。"
VERSION_NOTICE = "历史版本仅含门店公开内容，不含患者资料。"
STATS_NOTICE = "仅记录门店、指南版本、结果与时间，不含患者身份、问诊原文或检查数值。"
WITHDRAW_NOTICE = "已撤回当前版本；旧版本在版本历史中可追溯，原二维码指向恢复后的内容。"
PAUSED_NOTICE = "暂无可用版本，请以已核实的门店联系方式咨询；复查日期请自行核对医嘱。"
PUBLIC_NOTICE = "复查日期请自行核对医嘱；本页只提供门店公开说明。"
ALLOWED_RESULTS = frozenset({"view", "print", "official_link_open"})

_ZONE = timezone(timedelta(hours=8))


def iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, _ZONE).isoformat(timespec="seconds")


def bind_store(store_id: str, owner_user_id: str, status: str = "active") -> None:
    repository.bind_store(store_id, owner_user_id, status)


def require_store(user_id: str, store_id: str) -> Any:
    store = repository.get_store(user_id, store_id)
    if store is None:
        raise ApplicationError(404, "指南不存在")
    return store


def require_guide(user_id: str, guide_id: str) -> Any:
    guide = repository.get_guide(user_id, guide_id)
    if guide is None:
        raise ApplicationError(404, "指南不存在")
    return guide


def _published_items(version: Any) -> list[GuideItem]:
    return [
        GuideItem(
            key=item["key"], question=item["question"], answer=item["answer"],
            source_label=item["source_label"], verified_at=date.fromisoformat(version["confirmed_date"]),
            state="published",
        )
        for item in json.loads(version["items"])
    ]


def _guide(guide: Any, today: date) -> Guide:
    active = guide["active_version"]
    version = repository.get_version(guide["guide_id"], active) if active is not None else None
    if version is not None and date.fromisoformat(version["valid_until"]) < today:
        version = None  # 过期版本不再对患者可见
    if guide["store_status"] == "ended":
        status = "ended"
    elif active is None or version is None:
        status = "draft" if not repository.max_published_version(guide["guide_id"]) else "paused"
    else:
        status = "published"
    return Guide(
        guide_id=guide["guide_id"], store_id=guide["store_id"],
        store_name=guide["store_name"], status=status,
        version=active or 0, revision=guide["revision"],
        campus_scope=json.loads(guide["campus_scope"]),
        confirmed_date=date.fromisoformat(version["confirmed_date"]) if version else None,
        valid_until=date.fromisoformat(version["valid_until"]) if version else None,
        items=_published_items(version) if version else [],
        contact_label=guide["contact_label"], contact_phone=guide["contact_phone"],
        updated_at=iso(guide["updated_at"]),
    )


def _check_revision(guide: Any, expected_revision: int) -> None:
    if guide["revision"] != expected_revision:
        raise ApplicationError(409, "这份指南已更新，请查看最新修订号")


def create_guide(user_id: str, store_id: str, form: CreateGuide) -> Guide:
    require_store(user_id, store_id)
    with db.transaction():
        guide_id = db.new_id()[:20]
        code = f"QR-{store_id}-{db.new_id()[:8].upper()}"
        repository.insert_guide(
            guide_id, store_id, code, form.store_name, form.campus_scope,
            form.contact_label, form.contact_phone, db.now(),
        )
        return _guide(require_guide(user_id, guide_id), date.today())


def patch_guide(user_id: str, guide_id: str, form: PatchGuide) -> Guide:
    with db.transaction():
        guide = require_guide(user_id, guide_id)
        _check_revision(guide, form.expected_revision)  # 先归属、再修订号，避免存在性枚举
        repository.update_draft(
            guide_id,
            form.store_name if form.store_name is not None else guide["store_name"],
            form.campus_scope if form.campus_scope is not None else json.loads(guide["campus_scope"]),
            form.contact_label if form.contact_label is not None else guide["contact_label"],
            form.contact_phone if form.contact_phone is not None else guide["contact_phone"],
            [item.model_dump(mode="json") for item in form.items] if form.items is not None
            else json.loads(guide["draft_items"]),
            db.now(),
        )
        # 响应始终返回当前已发布条目，草稿改动不进入患者可见版本。
        return _guide(require_guide(user_id, guide_id), date.today())


def publish_guide(user_id: str, guide_id: str, form: PublishGuide) -> Guide:
    today = date.today()
    with db.transaction():
        guide = require_guide(user_id, guide_id)
        _check_revision(guide, form.expected_revision)
        if form.confirmed_date > today:
            raise ApplicationError(422, "确认日期不得晚于当前日期")
        if form.valid_until <= form.confirmed_date:
            raise ApplicationError(422, "有效期必须晚于最近确认日期")
        if form.valid_until < today:
            raise ApplicationError(422, "有效期已过")
        draft = json.loads(guide["draft_items"])
        if any(not item.get("source_label") for item in draft):
            raise ApplicationError(422, "存在未填写依据的条目")
        items = [
            {**item, "verified_at": form.confirmed_date.isoformat(), "state": "published"}
            for item in draft
        ]
        version = repository.max_published_version(guide_id) + 1
        now = db.now()
        repository.insert_version(
            guide_id, version, form.campus_scope, items,
            form.confirmed_date.isoformat(), form.valid_until.isoformat(),
            guide["contact_label"], form.contact_phone, now,
        )
        repository.set_active_version(guide_id, version, form.expected_revision + 1, now)
        return _guide(require_guide(user_id, guide_id), today)


def withdraw_guide(user_id: str, guide_id: str, form: WithdrawGuide) -> WithdrawResult:
    today = date.today()
    with db.transaction():
        guide = require_guide(user_id, guide_id)
        if guide["store_status"] == "ended":
            raise ApplicationError(409, "门店合作已结束")
        withdrawn_version = guide["active_version"]
        if withdrawn_version is None:
            raise ApplicationError(409, "当前版本已撤回")
        repository.mark_withdrawn(guide_id, withdrawn_version, db.now())
        restored = None
        if form.restore_latest_valid:
            candidate = repository.latest_active_version(
                guide_id, withdrawn_version, today.isoformat()
            )
            restored = candidate["version"] if candidate else None
        repository.set_active_version(guide_id, restored, None, db.now())
        status = "published" if restored is not None else "paused"
        return WithdrawResult(
            guide_id=guide_id, store_id=guide["store_id"], status=status,
            active_version=restored, restored_version=restored,
            withdrawn_version=withdrawn_version, withdrawn_at=iso(db.now()), notice=WITHDRAW_NOTICE,
        )


def versions(user_id: str, guide_id: str, limit: int, offset: int) -> VersionList:
    guide = require_guide(user_id, guide_id)
    rows, total = repository.list_versions(guide_id, limit, offset)
    today = date.today().isoformat()
    items = []
    for row in rows:
        if row["version"] == guide["active_version"]:
            state = "active"
        elif row["state"] == "withdrawn":
            state = "withdrawn"
        elif row["valid_until"] and row["valid_until"] < today:
            state = "expired"
        else:
            state = "expired"  # 已被更新版本取代，不再对外生效
        items.append(VersionItem(
            version=row["version"], state=state,
            confirmed_date=date.fromisoformat(row["confirmed_date"]) if row["confirmed_date"] else None,
            valid_until=date.fromisoformat(row["valid_until"]) if row["valid_until"] else None,
            published_at=iso(row["published_at"]), withdrawn_at=iso(row["withdrawn_at"]),
        ))
    return VersionList(guide_id=guide_id, items=items, total=total, notice=VERSION_NOTICE)


def record_event(store_id: str, version: int, result: str) -> None:
    """只接收四元组；不提供任何可写入姓名/原文/检查值的参数。"""
    if result not in ALLOWED_RESULTS:
        raise ApplicationError(422, "统计结果类型不支持")
    repository.insert_event(db.new_id(), store_id, version, result, db.now())


def public_guide(guide_code: str) -> PublicGuide:
    guide = repository.get_guide_by_code(guide_code)
    if guide is None or guide["store_status"] == "ended":
        raise ApplicationError(404, "指南未找到")
    today = date.today()
    active = guide["active_version"]
    version = repository.get_version(guide["guide_id"], active) if active is not None else None
    if version is not None and date.fromisoformat(version["valid_until"]) < today:
        version = None
    if version is not None:
        items = [
            PublicItem(
                key=item["key"], question=item["question"], answer=item["answer"],
                source_label=item["source_label"], verified_at=date.fromisoformat(version["confirmed_date"]),
            )
            for item in json.loads(version["items"])
        ]
        contact = Contact(label=version["contact_label"], phone=version["contact_phone"])
        record_event(guide["store_id"], active, "view")
        return PublicGuide(
            guide_code=guide_code, store_name=guide["store_name"], status="published",
            version=active, campus_scope=json.loads(version["campus_scope"]),
            confirmed_date=date.fromisoformat(version["confirmed_date"]),
            valid_until=date.fromisoformat(version["valid_until"]),
            items=items, print_items=[PrintItem(key=i.key, text=i.answer) for i in items],
            contact=contact, disclaimer=DISCLAIMER, emergency_note=EMERGENCY_NOTE, notice=PUBLIC_NOTICE,
        )
    return PublicGuide(
        guide_code=guide_code, store_name=guide["store_name"], status="paused",
        version=None, campus_scope=json.loads(guide["campus_scope"]),
        confirmed_date=None, valid_until=None, items=[], print_items=[],
        contact=Contact(label=guide["contact_label"], phone=guide["contact_phone"]),
        disclaimer=DISCLAIMER, emergency_note=EMERGENCY_NOTE, notice=PAUSED_NOTICE,
    )


def stats(user_id: str, store_id: str) -> Stats:
    require_store(user_id, store_id)
    rows = repository.aggregate_stats(store_id)
    return Stats(
        store_id=store_id,
        items=[StatsItem(
            version=row["version"], result=row["result"], count=row["count"], last_at=iso(row["last_at"]),
        ) for row in rows],
        generated_at=iso(db.now()), notice=STATS_NOTICE,
    )
