import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime

from core import config, db
from core.exceptions import ApplicationError

from ..growth_book import repository as growth_repository
from ..growth_book.schemas import Exam
from . import plan_rules, repository
from .schemas import (
    AdviceIn,
    AvailabilityOut,
    BasisOut,
    BringItem,
    CompleteMilestone,
    CreatePlan,
    MilestoneOut,
    MilestonePatch,
    NextDue,
    PatchPlan,
    PlanListOut,
    PlanOut,
    PlanSummary,
    PrintOut,
    PrintRequest,
    ReminderListOut,
    ReminderOut,
    Replan,
    RulesOut,
    SkipMilestone,
    WatchItem,
)

NOTICE_VERSION = "child-vision-plan-v1"
IDEMPOTENCY_SECONDS = 24 * 60 * 60
LISTABLE_STATUSES = ("draft", "active", "paused", "completed")


# ---------------------------------------------------------------------------
# 许可与归属
# ---------------------------------------------------------------------------
def _require_collection() -> None:
    if not config.CHILD_VISION_PLAN_COLLECTION_ENABLED:
        raise ApplicationError(503, "视力规划暂时停止新增和修改。已有计划仍可查看、打印与删除。")


def _plan_owned_child(owner_id: str, child_id: str) -> dict:
    child = growth_repository.get_child(owner_id, child_id)
    if child is None:
        raise ApplicationError(404, "成长册不存在")
    return child.model_dump()


def _owned_plan(owner_id: str, plan_id: str) -> sqlite3.Row:
    row = repository.get_plan(owner_id, plan_id)
    if row is None:
        raise ApplicationError(404, "计划不存在")
    return row


def _require_revision(row: sqlite3.Row, expected: int) -> None:
    if row["revision"] != expected:
        raise ApplicationError(409, "这份计划已更新，请查看最新版本")


def _require_notice(version: str) -> None:
    if version != NOTICE_VERSION:
        raise ApplicationError(422, "规划说明已更新，请刷新页面并重新确认")


def _selected_exams(child_id: str, exam_ids: list[str]) -> list[Exam]:
    available = {exam.id: exam for exam in growth_repository.list_exams(child_id)}
    missing = [exam_id for exam_id in exam_ids if exam_id not in available]
    if missing:
        raise ApplicationError(422, "所选检查记录不存在")
    selected = [available[exam_id] for exam_id in exam_ids]
    if any(exam.review == "laterality_conflict" for exam in selected):
        raise ApplicationError(422, "请先按检查单原文核对眼别，再生成计划")
    return selected


def _advices(items: list[AdviceIn], exams: list[Exam]) -> list[plan_rules.Advice]:
    by_id = {exam.id: exam for exam in exams}
    result = []
    for item in items:
        exam = by_id[item.exam_id]
        result.append(
            plan_rules.Advice(
                exam_id=item.exam_id,
                quote=item.quote,
                source=item.source,
                anchor=item.written_on or exam.exam_date,
            )
        )
    return result


def _digest(payload: dict) -> str:
    normalized = json.dumps(payload, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha256(normalized.encode()).hexdigest()


def _iso(value: float) -> datetime:
    return datetime.fromtimestamp(value, UTC)


def _date(raw: str | None) -> date | None:
    return date.fromisoformat(raw) if raw else None


# ---------------------------------------------------------------------------
# 组装响应
# ---------------------------------------------------------------------------
def _milestone(row: sqlite3.Row, existing_exams: set[str]) -> MilestoneOut:
    basis_ref = row["basis_ref"]
    basis_missing = (
        row["basis_kind"] == "advice"
        and basis_ref.startswith("advice:")
        and basis_ref.split(":", 1)[1] not in existing_exams
    )
    due_start, due_end = _date(row["due_start"]), _date(row["due_end"])
    done_on = _date(row["done_on"])
    outside = bool(
        done_on and due_start and due_end and not (due_start <= done_on <= due_end)
    )
    return MilestoneOut(
        id=row["id"],
        seq=row["seq"],
        due_start=due_start,
        due_end=due_end,
        date_note=row["date_note"],
        visit_type=row["visit_type"],
        bring=[BringItem(**item) for item in json.loads(row["bring_json"])],
        ask=json.loads(row["ask_json"]),
        watch=[WatchItem(**item) for item in json.loads(row["watch_json"])],
        basis_kind=row["basis_kind"],
        basis_ref=basis_ref,
        status=row["status"],
        confirmed=bool(row["confirmed"]),
        done_exam_id=row["done_exam_id"],
        done_on=done_on,
        outside_window=outside,
        basis_missing=basis_missing,
    )


def _details(row: sqlite3.Row, *, warning: str | None = None, suggest_replan: bool = False) -> PlanOut:
    milestones = repository.list_milestones(row["id"])
    references = [
        item["basis_ref"].split(":", 1)[1]
        for item in milestones
        if item["basis_kind"] == "advice" and item["basis_ref"].startswith("advice:")
    ]
    existing = repository.existing_exam_ids(references)
    return PlanOut(
        id=row["id"],
        child_id=row["child_id"],
        status=row["status"],
        revision=row["revision"],
        rule_version=row["rule_version"],
        emergency_rule_version=row["emergency_rule_version"],
        consent_version=row["consent_version"],
        basis=BasisOut(**json.loads(row["basis_json"])),
        milestones=[_milestone(item, existing) for item in milestones],
        activated_at=_iso(row["activated_at"]) if row["activated_at"] else None,
        created_at=_iso(row["created_at"]),
        updated_at=_iso(row["updated_at"]),
        notices=list(plan_rules.PLAN_NOTICES),
        warning=warning,
        suggest_replan=suggest_replan,
    )


def availability() -> AvailabilityOut:
    return AvailabilityOut(
        collection_enabled=config.CHILD_VISION_PLAN_COLLECTION_ENABLED,
        rule_version=plan_rules.PLAN_RULE_VERSION,
        emergency_rule_version=plan_rules.EMERGENCY_RULE_VERSION,
    )


def rules() -> RulesOut:
    payload = plan_rules.rules_payload()
    return RulesOut(**payload)


# ---------------------------------------------------------------------------
# 创建
# ---------------------------------------------------------------------------
def create_plan(owner_id: str, child_id: str, form: CreatePlan) -> tuple[PlanOut, bool]:
    digest = _digest(form.model_dump(mode="json"))
    with db.transaction():
        now = db.now()
        repository.expire_requests(now)
        previous = repository.get_request(owner_id, form.request_id)
        if previous is not None:
            if previous["plan_id"] is None:
                raise ApplicationError(410, "这次创建的计划已删除")
            if previous["request_digest"] != digest:
                raise ApplicationError(409, "此请求已用于其他内容，请核对之前的创建结果")
            return _details(_owned_plan(owner_id, previous["plan_id"])), False

        _require_collection()
        child = _plan_owned_child(owner_id, child_id)
        _require_notice(form.consent.notice_version)
        if plan_rules.template(form.basis.template_key) is None:
            raise ApplicationError(422, "所选随访模板不存在")

        exams = _selected_exams(child["id"], form.basis.exam_ids)
        drafts, conflict = plan_rules.build_milestones(
            _advices(form.basis.advice, exams), form.basis.template_key, form.basis.exam_ids,
            date.today(),
        )
        if conflict:
            raise ApplicationError(422, "两份材料的复查时间不一致，请先按原件核对")

        plan_id = db.new_id()
        basis = form.basis.model_dump(mode="json")
        repository.insert_plan(
            owner_id, plan_id, child["id"], form.request_id, basis,
            plan_rules.PLAN_RULE_VERSION, plan_rules.EMERGENCY_RULE_VERSION,
            form.consent.notice_version, now,
        )
        repository.insert_milestones(plan_id, owner_id, drafts, now)
        repository.insert_request(owner_id, form.request_id, plan_id, digest, now + IDEMPOTENCY_SECONDS)
        repository.insert_event(owner_id, plan_id, None, "created", None, "draft", plan_rules.PLAN_RULE_VERSION, now)
        return _details(_owned_plan(owner_id, plan_id)), True


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------
def list_plans(owner_id: str, child_id: str, status: str | None) -> PlanListOut:
    statuses: list[str] = []
    if status:
        statuses = [item.strip() for item in status.split(",") if item.strip()]
        if not statuses or any(item not in LISTABLE_STATUSES for item in statuses):
            raise ApplicationError(422, "状态筛选无效")

    with db.transaction(write=False):
        child = _plan_owned_child(owner_id, child_id)
        rows = repository.list_plans(owner_id, child["id"], statuses)
        items = []
        for row in rows:
            next_due = None
            for item in repository.list_milestones(row["id"]):
                if item["status"] == "pending":
                    next_due = NextDue(
                        milestone_id=item["id"],
                        due_start=_date(item["due_start"]),
                        due_end=_date(item["due_end"]),
                    )
                    break
            items.append(
                PlanSummary(
                    id=row["id"], status=row["status"], revision=row["revision"],
                    rule_version=row["rule_version"], next_due=next_due,
                    updated_at=_iso(row["updated_at"]),
                )
            )
    return PlanListOut(items=items)


def plan_details(owner_id: str, plan_id: str) -> PlanOut:
    with db.transaction(write=False):
        return _details(_owned_plan(owner_id, plan_id))


# ---------------------------------------------------------------------------
# 调整窗口与状态
# ---------------------------------------------------------------------------
def _apply_patches(
    owner_id: str, row: sqlite3.Row, patches: list[MilestonePatch], now: float,
) -> str | None:
    """写入家长确认过的节点改动，返回需要提示的警告。

    规则给出的节点如果被家长填了确切的日期，就改成「家长自定」，不再冒充规则。
    """
    existing = {item["id"]: item for item in repository.list_milestones(row["id"])}
    tpl = plan_rules.template(json.loads(row["basis_json"])["template_key"])
    cap = plan_rules.window_cap(tpl) if tpl is not None else None
    warning: str | None = None

    for patch in patches:
        milestone = existing.get(patch.id)
        if milestone is None:
            raise ApplicationError(404, "随访节点不存在")
        if milestone["status"] != "pending":
            raise ApplicationError(409, "该节点已完成或已跳过，不能再修改")

        start = patch.due_start or _date(milestone["due_start"])
        end = patch.due_end or _date(milestone["due_end"])
        if start and end and start > end:
            raise ApplicationError(422, "复查窗口的开始日期不能晚于结束日期")

        fields: dict = {}
        note = milestone["date_note"]
        basis_kind = milestone["basis_kind"]
        if patch.due_start is not None:
            fields["due_start"] = patch.due_start.isoformat()
            old_start = _date(milestone["due_start"])
            if basis_kind == "rule":
                fields["basis_kind"] = "parent"
                fields["basis_ref"] = "parent"
                note = "家长自定"
            elif old_start is not None and patch.due_start < old_start:
                note = "家长提前"
        if patch.due_end is not None:
            fields["due_end"] = patch.due_end.isoformat()

        if start and end and cap is not None and (end - start).days > cap:
            if milestone["basis_kind"] == "rule":
                raise ApplicationError(422, "随访窗口不能晚于规则上限")
            warning = "outside_rule_window"

        if patch.confirmed is not None:
            fields["confirmed"] = 1 if patch.confirmed else 0
        if patch.bring is not None:
            fields["bring_json"] = json.dumps([item.model_dump(mode="json") for item in patch.bring], ensure_ascii=False)
        if patch.ask is not None:
            fields["ask_json"] = json.dumps(patch.ask, ensure_ascii=False)
        if note != milestone["date_note"]:
            fields["date_note"] = note
        repository.update_milestone(owner_id, patch.id, fields, now)
    return warning


def _supersede_all(owner_id: str, plan_id: str, now: float) -> None:
    repository.supersede_pending(plan_id, owner_id, now)


def patch_plan(owner_id: str, plan_id: str, form: PatchPlan) -> PlanOut:
    with db.transaction():
        now = db.now()
        row = _owned_plan(owner_id, plan_id)
        _require_revision(row, form.expected_revision)
        action = form.action
        if action in ("activate", "adjust"):
            _require_collection()

        if action == "activate":
            if row["status"] != "draft":
                raise ApplicationError(409, "只有草稿可以激活")
            warning = _apply_patches(owner_id, row, form.milestones or [], now)
            unconfirmed = [item for item in repository.list_milestones(plan_id) if not item["confirmed"]]
            if unconfirmed:
                raise ApplicationError(422, "请先逐项核对并确认每个随访节点")
            repository.touch_plan(owner_id, plan_id, now=now, status="active", activate=True)
            repository.insert_event(owner_id, plan_id, None, "activated", "draft", "active",
                                    plan_rules.PLAN_RULE_VERSION, now)

        elif action == "adjust":
            if row["status"] not in ("draft", "active"):
                raise ApplicationError(409, "这份计划已结束，不能再调整")
            warning = _apply_patches(owner_id, row, form.milestones or [], now)
            repository.touch_plan(owner_id, plan_id, now=now)
            repository.insert_event(owner_id, plan_id, None, "adjusted",
                                    row["status"], row["status"], plan_rules.PLAN_RULE_VERSION, now)

        elif action == "pause":
            if row["status"] != "active":
                raise ApplicationError(409, "只有进行中的计划可以暂停")
            warning = None
            repository.touch_plan(owner_id, plan_id, now=now, status="paused")
            repository.insert_event(owner_id, plan_id, None, "paused", "active", "paused",
                                    plan_rules.PLAN_RULE_VERSION, now)

        elif action == "resume":
            if row["status"] != "paused":
                raise ApplicationError(409, "只有已暂停的计划可以恢复")
            warning = None
            repository.touch_plan(owner_id, plan_id, now=now, status="active")
            repository.insert_event(owner_id, plan_id, None, "resumed", "paused", "active",
                                    plan_rules.PLAN_RULE_VERSION, now)

        else:
            if row["status"] not in ("active", "paused"):
                raise ApplicationError(409, "只有进行中或已暂停的计划可以结束")
            warning = None
            _supersede_all(owner_id, plan_id, now)
            repository.touch_plan(owner_id, plan_id, now=now, status="completed")
            repository.insert_event(owner_id, plan_id, None, "completed", row["status"], "completed",
                                    plan_rules.PLAN_RULE_VERSION, now)

        return _details(_owned_plan(owner_id, plan_id), warning=warning)


# ---------------------------------------------------------------------------
# 完成与跳过
# ---------------------------------------------------------------------------
def complete_milestone(
    owner_id: str, plan_id: str, milestone_id: str, form: CompleteMilestone,
) -> PlanOut:
    with db.transaction():
        now = db.now()
        row = _owned_plan(owner_id, plan_id)
        if row["status"] not in ("active", "paused"):
            raise ApplicationError(409, "请先激活计划，再记录完成情况")
        milestone = repository.get_milestone(owner_id, plan_id, milestone_id)
        if milestone is None:
            raise ApplicationError(404, "随访节点不存在")
        if milestone["status"] != "pending":
            raise ApplicationError(409, "该节点已完成或已跳过")

        exams = {exam.id: exam for exam in growth_repository.list_exams(row["child_id"])}
        exam = exams.get(form.exam_id)
        if exam is None:
            raise ApplicationError(422, "所选检查记录不属于这个孩子")

        repository.update_milestone(
            owner_id, milestone_id,
            {"status": "done", "done_exam_id": exam.id, "done_on": form.completed_on.isoformat()},
            now,
        )
        repository.insert_event(owner_id, plan_id, milestone_id, "completed", "pending", "done",
                                plan_rules.PLAN_RULE_VERSION, now)

        # 新检查单里出现「复查」「随访」只作为提示，不替家长改下一轮日期。
        hint = "复查" in exam.source_text or "随访" in exam.source_text
        return _details(_owned_plan(owner_id, plan_id), suggest_replan=hint)


def skip_milestone(
    owner_id: str, plan_id: str, milestone_id: str, form: SkipMilestone,
) -> PlanOut:
    with db.transaction():
        now = db.now()
        row = _owned_plan(owner_id, plan_id)
        if row["status"] not in ("active", "paused"):
            raise ApplicationError(409, "请先激活计划，再记录未完成原因")
        milestone = repository.get_milestone(owner_id, plan_id, milestone_id)
        if milestone is None:
            raise ApplicationError(404, "随访节点不存在")
        if milestone["status"] != "pending":
            raise ApplicationError(409, "该节点已完成或已跳过")

        repository.update_milestone(
            owner_id, milestone_id,
            {"status": "skipped", "skip_reason": form.reason, "skip_note": form.note},
            now,
        )
        repository.insert_event(owner_id, plan_id, milestone_id, "skipped", "pending", "skipped",
                                plan_rules.PLAN_RULE_VERSION, now)
        return _details(_owned_plan(owner_id, plan_id))


# ---------------------------------------------------------------------------
# 重新规划
# ---------------------------------------------------------------------------
def replan(owner_id: str, plan_id: str, form: Replan) -> PlanOut:
    digest = _digest(form.model_dump(mode="json"))
    with db.transaction():
        now = db.now()
        repository.expire_requests(now)
        previous = repository.get_request(owner_id, form.request_id)
        if previous is not None:
            if previous["plan_id"] is None:
                raise ApplicationError(410, "这次创建的计划已删除")
            if previous["request_digest"] != digest:
                raise ApplicationError(409, "此请求已用于其他内容，请核对之前的创建结果")
            return _details(_owned_plan(owner_id, previous["plan_id"]))

        _require_collection()
        row = _owned_plan(owner_id, plan_id)
        if row["status"] == "completed":
            raise ApplicationError(409, "这份计划已结束，请新建一份")
        if row["status"] == "draft":
            raise ApplicationError(409, "草稿阶段请直接调整，不必重新规划")

        exams = _selected_exams(row["child_id"], form.exam_ids)
        template_key = json.loads(row["basis_json"])["template_key"]
        drafts, conflict = plan_rules.build_milestones(
            _advices(form.advice, exams), template_key, form.exam_ids, date.today(),
        )
        if conflict:
            raise ApplicationError(422, "两份材料的复查时间不一致，请先按原件核对")

        kept = [item for item in repository.list_milestones(plan_id) if item["status"] != "superseded"]
        if form.supersede_remaining:
            repository.supersede_pending(plan_id, owner_id, now)
        else:
            undated = [item["id"] for item in kept if item["status"] == "pending" and not item["due_start"]]
            repository.supersede_pending(plan_id, owner_id, now, only_ids=undated)

        alive = [item for item in repository.list_milestones(plan_id) if item["status"] != "superseded"]
        if len(alive) + len(drafts) > 6:
            raise ApplicationError(422, "节点超过 6 个，请先完成或结束旧节点")

        basis = json.loads(row["basis_json"])
        basis["exam_ids"] = form.exam_ids
        basis["advice"] = [item.model_dump(mode="json") for item in form.advice]
        start_seq = max([item["seq"] for item in repository.list_milestones(plan_id)] or [0]) + 1
        repository.insert_milestones(plan_id, owner_id, drafts, now, start_seq=start_seq)
        repository.touch_plan(owner_id, plan_id, now=now, basis=basis)
        repository.insert_request(owner_id, form.request_id, plan_id, digest, now + IDEMPOTENCY_SECONDS)
        repository.insert_event(owner_id, plan_id, None, "replanned", row["status"], row["status"],
                                plan_rules.PLAN_RULE_VERSION, now)
        return _details(_owned_plan(owner_id, plan_id))


# ---------------------------------------------------------------------------
# 打印与提醒
# ---------------------------------------------------------------------------
def print_data(owner_id: str, plan_id: str, form: PrintRequest) -> PrintOut:
    with db.transaction(write=False):
        row = _owned_plan(owner_id, plan_id)
        child = _plan_owned_child(owner_id, row["child_id"])
        milestones = [item for item in repository.list_milestones(plan_id) if item["status"] != "superseded"]
        if form.milestone_ids is not None:
            wanted = set(form.milestone_ids)
            milestones = [item for item in milestones if item["id"] in wanted]
            if len(milestones) != len(wanted):
                raise ApplicationError(404, "所选随访节点不存在")
        references = [
            item["basis_ref"].split(":", 1)[1]
            for item in milestones
            if item["basis_kind"] == "advice"
        ]
        existing = repository.existing_exam_ids(references)
        return PrintOut(
            child_nickname=child["nickname"],
            generated_at=_iso(db.now()),
            rule_version=row["rule_version"],
            emergency_rule_version=row["emergency_rule_version"],
            milestones=[_milestone(item, existing) for item in milestones],
            notices=list(plan_rules.PLAN_NOTICES) + [
                "出现突然视力下降、眼痛或眼外伤，立即就医，不要等复查日期。",
            ],
        )


def reminders(owner_id: str, window_days: int) -> ReminderListOut:
    today = date.today()
    horizon = today.toordinal() + window_days
    with db.transaction(write=False):
        items: list[ReminderOut] = []
        overdue = 0
        for plan in repository.active_plans(owner_id):
            child = growth_repository.get_child(owner_id, plan["child_id"])
            if child is None:
                continue
            for milestone in repository.list_milestones(plan["id"]):
                if milestone["status"] != "pending":
                    continue
                end = _date(milestone["due_end"])
                if end is None:
                    state = "upcoming"
                elif end.toordinal() < today.toordinal():
                    state = "overdue"
                elif milestone["due_start"] and _date(milestone["due_start"]).toordinal() <= today.toordinal():
                    state = "due"
                elif end.toordinal() <= horizon:
                    state = "upcoming"
                else:
                    continue
                if state == "overdue":
                    overdue += 1
                items.append(
                    ReminderOut(
                        plan_id=plan["id"], child_id=plan["child_id"], child_nickname=child.nickname,
                        milestone_id=milestone["id"], due_start=_date(milestone["due_start"]),
                        due_end=end, visit_type=milestone["visit_type"], state=state,
                    )
                )
    items.sort(key=lambda item: (item.due_end is None, item.due_end or date.max, item.plan_id))
    return ReminderListOut(items=items, overdue_count=overdue)


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------
def delete_plan(owner_id: str, plan_id: str) -> None:
    with db.transaction():
        now = db.now()
        _owned_plan(owner_id, plan_id)
        repository.insert_event(owner_id, plan_id, None, "revoked", None, "revoked",
                                plan_rules.PLAN_RULE_VERSION, now)
        repository.clear_request_plan(owner_id, plan_id)
        if not repository.delete_plan(owner_id, plan_id):
            raise ApplicationError(404, "计划不存在")
