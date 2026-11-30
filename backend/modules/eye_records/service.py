from datetime import date

from pydantic import ValidationError

from core import config, db
from core.exceptions import ApplicationError

from . import repository
from .schemas import (
    REVIEW_TRIGGER_FIELDS,
    Child,
    ChildOverview,
    ChildRecords,
    CreateChild,
    CreateExam,
    Exam,
    ExamFields,
    ExamPatch,
    EyeValues,
    MissingItem,
    SummaryOut,
    SummaryRequest,
)


CONSENT_VERSION = "growth-book-1"
CONFLICT_DETAIL = "这条记录已被更新，请查看最新内容"
PROJECT_LOCKED_DETAIL = "记录的检查项目不能修改，请删除后重新录入"
SOURCE_TEXT_REQUIRED_DETAIL = "请输入检查单原文摘录"
EYE_VALUES_REQUIRED_DETAIL = "请填写所选检查项目对应的逐眼数值"
PENDING_FALLBACK_DETAIL = "请检查所填内容是否完整"
VALUE_ERROR_PREFIX = "Value error, "

# 摘要缺项代码的固定顺序：同一记录内按这个顺序输出。
MISSING_CODE_ORDER = (
    "date_pending",
    "unit_missing",
    "method_missing",
    "eye_missing",
    "review_pending",
    "laterality_conflict",
)
REFRACTION_FIELDS = ("sphere", "cylinder", "axis")
SINGLE_VALUE_FIELDS = ("value",)


def _require_collection_enabled() -> None:
    if not config.EYE_RECORDS_COLLECTION_ENABLED:
        raise ApplicationError(503, "成长册目前开放虚构资料演练")


def _owned_child(owner_id: str, child_id: str) -> Child:
    child = repository.get_child(owner_id, child_id)
    if child is None:
        raise ApplicationError(404, "成长册不存在")
    return child


def list_children(owner_id: str) -> list[Child]:
    return repository.list_children(owner_id)


def create_child(owner_id: str, form: CreateChild) -> Child:
    _require_collection_enabled()
    return repository.add_child(owner_id, form.request_id, form.nickname, CONSENT_VERSION)


def child_records(
    owner_id: str, child_id: str, selected_ids: list[str] | None = None,
) -> ChildRecords:
    with db.transaction(write=False):
        child = _owned_child(owner_id, child_id)
        records = repository.list_exams(child.id)
    if selected_ids is not None:
        selected = set(selected_ids)
        records = [record for record in records if record.id in selected]
        if len(records) != len(selected):
            raise ApplicationError(404, "所选检查记录不存在")
    records.sort(key=lambda record: (record.exam_date or date.min, record.created_at, record.id), reverse=True)
    return ChildRecords(**child.model_dump(), records=records)


def create_exam(owner_id: str, child_id: str, form: CreateExam) -> Exam:
    with db.transaction():
        child = _owned_child(owner_id, child_id)
        previous = repository.request_result(owner_id, child.id, form.request_id, channel="growth")
        if previous is not None and previous["deleted"]:
            raise ApplicationError(404, "检查记录不存在")
        _require_collection_enabled()
        fields = ExamFields.model_validate(form.model_dump(exclude={"request_id"}))
        return repository.add_exam(child.id, form.request_id, fields)


def delete_child(owner_id: str, child_id: str) -> None:
    if not repository.delete_child(owner_id, child_id):
        raise ApplicationError(404, "成长册不存在")


def delete_exam(owner_id: str, child_id: str, exam_id: str) -> None:
    with db.transaction():
        child = _owned_child(owner_id, child_id)
        if not repository.delete_exam(child.id, exam_id):
            raise ApplicationError(404, "检查记录不存在")


# ---------------------------------------------------------------------------
# 编辑与补录
# ---------------------------------------------------------------------------
def _flat_eyes(eyes: object) -> dict[str, dict[str, str]]:
    """把逐眼数值归一化成可深比较的形态：丢掉未填的键，`None` 与缺键等价。"""
    if not eyes:
        return {}
    flat: dict[str, dict[str, str]] = {}
    for eye, values in eyes.items():  # type: ignore[union-attr]
        raw = values.model_dump() if isinstance(values, EyeValues) else dict(values)
        filled = {field: text for field, text in raw.items() if text is not None}
        if filled:
            flat[eye] = filled
    return flat


def _comparable(name: str, value: object) -> object:
    if name == "exam_date":
        return value.isoformat() if isinstance(value, date) else value
    if name == "eyes":
        return _flat_eyes(value)
    return value


def _structure_changed(current: Exam, submitted: dict[str, object]) -> bool:
    """结构化字段是否被真正改动（提交值与库中相同不算改动）。"""
    for name in REVIEW_TRIGGER_FIELDS:
        if name not in submitted:
            continue
        if _comparable(name, submitted[name]) != _comparable(name, getattr(current, name)):
            return True
    return False


def _merge(current: Exam, submitted: dict[str, object]) -> dict[str, object]:
    """把本次提交的键盖到库中原值上，得到一份完整的 `ExamFields` 输入。"""
    merged: dict[str, object] = {
        name: getattr(current, name) for name in ExamFields.model_fields
    }
    for name, value in submitted.items():
        if name == "project":
            if value != current.project:
                raise ApplicationError(422, PROJECT_LOCKED_DETAIL)
            continue
        if name == "source_text":
            # 原文不允许被空值或全空白覆盖；显式传 null 与传 "" 同样拒绝。
            if not isinstance(value, str) or not value.strip():
                raise ApplicationError(422, SOURCE_TEXT_REQUIRED_DETAIL)
            merged[name] = value
            continue
        if name == "eyes" and value is None:
            # `{}` 表示清空逐眼数值（合法）；`null` 不接受。
            raise ApplicationError(422, EYE_VALUES_REQUIRED_DETAIL)
        merged[name] = value
    return merged


def _business_detail(error: ValidationError) -> str:
    """取出 pydantic 校验里由业务校验器抛出的中文消息。

    合并后的整体校验抛的是 `pydantic.ValidationError`，不是 FastAPI 的
    `RequestValidationError`，`main.py` 的处理器接不到；必须在这里转成
    `ApplicationError(422, 中文)`，否则会退化成 500。
    """
    for item in error.errors():
        message = str(item.get("msg") or "")
        if message.startswith(VALUE_ERROR_PREFIX):
            return message[len(VALUE_ERROR_PREFIX):]
    return PENDING_FALLBACK_DETAIL


def _validated(merged: dict[str, object]) -> ExamFields:
    try:
        return ExamFields.model_validate(merged)
    except ValidationError as error:
        raise ApplicationError(422, _business_detail(error)) from None


def patch_exam(owner_id: str, child_id: str, exam_id: str, form: ExamPatch) -> Exam:
    """部分更新一条检查记录。判定顺序固定：归属 → 开关 → 记录 → 版本 → 字段。"""
    with db.transaction():
        child = _owned_child(owner_id, child_id)
        _require_collection_enabled()
        current = repository.get_exam(child.id, exam_id)
        if current is None:
            raise ApplicationError(404, "检查记录不存在")
        if form.expected_revision != current.revision:
            raise ApplicationError(409, CONFLICT_DETAIL)

        submitted = form.model_dump(exclude_unset=True, exclude={"expected_revision"})
        merged = _merge(current, submitted)
        # 改了结构化字段却没提交 review：家长要重新对照原件核对，回落待核对。
        if "review" not in submitted and _structure_changed(current, submitted):
            merged["review"] = "pending"
        fields = _validated(merged)

        updated = repository.update_exam(
            child.id, exam_id, form.expected_revision, fields, db.now(),
        )
        if updated is None:
            # 读到写之间版本被别处推进：写语句的 `AND revision = ?` 兜住并发窗口。
            raise ApplicationError(409, CONFLICT_DETAIL)
        return updated


# ---------------------------------------------------------------------------
# 复诊摘要（只读）
# ---------------------------------------------------------------------------
def _blank(value: object) -> bool:
    return value is None or not str(value).strip()


def _required_eye_fields(project: str) -> tuple[str, ...]:
    return REFRACTION_FIELDS if project == "refraction" else SINGLE_VALUE_FIELDS


def _side_missing(record: Exam, eye: str) -> bool:
    """该侧「应有的一侧」是否缺数据：不判定数值语义，任缺即算。

    `0`、`0.00` 这类家长照抄的实数算已载明；只有空值或空白字符串才算缺。
    """
    values = record.eyes.get(eye)
    if not values:
        return True
    raw = values.model_dump()
    return any(_blank(raw.get(field)) for field in _required_eye_fields(record.project))


def derived_missing(record: Exam) -> list[str]:
    """从记录本身推导缺项原因码：只读记录，不补写、不推测、不改原文。"""
    codes: list[str] = []
    if record.exam_date is None:
        codes.append("date_pending")
    if _blank(record.unit):
        codes.append("unit_missing")
    if _blank(record.method):
        codes.append("method_missing")
    # 眼别冲突的记录 eyes 必为空，缺是设计结果而非漏抄，因此不报 eye_missing。
    if record.review != "laterality_conflict" and any(
        _side_missing(record, eye) for eye in ("right", "left")
    ):
        codes.append("eye_missing")
    if record.review == "pending":
        codes.append("review_pending")
    if record.review == "laterality_conflict":
        codes.append("laterality_conflict")
    return codes


def build_summary(owner_id: str, child_id: str, form: SummaryRequest) -> SummaryOut:
    """把选中的记录合成结构化摘要。只读路径：不改库、不写统计、不生成文件。"""
    with db.transaction(write=False):
        child = _owned_child(owner_id, child_id)
        records = repository.list_exams(child.id)

    selected = set(form.record_ids)
    by_id = {record.id: record for record in records if record.id in selected}
    if len(by_id) != len(selected):
        raise ApplicationError(404, "所选检查记录不存在")

    # 按检查日期从早到晚；无日期的记录排最后，同日期按录入时刻与 ID 兜底。
    ordered = sorted(
        by_id.values(),
        key=lambda record: (
            record.exam_date is None,
            record.exam_date or date.min,
            record.created_at,
            record.id,
        ),
    )
    order_index = {code: index for index, code in enumerate(MISSING_CODE_ORDER)}
    missing = [
        MissingItem(exam_id=record.id, code=code)
        for record in ordered
        for code in sorted(derived_missing(record), key=lambda item: order_index[item])
    ]
    question = form.question if form.question and form.question.strip() else None
    return SummaryOut(
        child=child,
        generated_at=db.now(),
        records=ordered,
        missing=missing,
        question=question,
    )


# ---------------------------------------------------------------------------
# 多孩子总览（只读）
# ---------------------------------------------------------------------------
def children_overview(owner_id: str) -> list[ChildOverview]:
    with db.transaction(write=False):
        return repository.overview(owner_id)

# ---------------------------------------------------------------------------
# 儿童视力随访计划（原 modules/child_vision/service.py）
# ---------------------------------------------------------------------------

import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime

from core import config, db
from core.exceptions import ApplicationError
from modules.eye_records.schemas import Exam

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
    child = repository.get_child(owner_id, child_id)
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
    available = {exam.id: exam for exam in repository.list_exams(child_id)}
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

        exams = {exam.id: exam for exam in repository.list_exams(row["child_id"])}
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
            child = repository.get_child(owner_id, plan["child_id"])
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

# ---------------------------------------------------------------------------
# 眼健康档案（原 modules/eye_records/archive_service.py）
# ---------------------------------------------------------------------------

import base64
import hashlib
import hmac
import json
from datetime import UTC, date, datetime

from core import config, db
from core.exceptions import ApplicationError

from .comparison import compare
from .schemas import (
    ORDERED_EYES, ORDERED_METRICS, Availability, Comparison, CorrectRecord, CreateRecord, DateStatus,
    EnableSelf, Member, Members, PrintData, Record, RecordData, RecordDetail, RecordResult, Timeline,
    source_lines,
)
from .schemas import Child

ARCHIVE_CONSENT_VERSION = "eye-health-archive-1"
MISSING = "档案或记录不存在"
CLOSED = "档案资料收集暂未开放"
CONSENT_CHANGED = "同意说明已更新，请重新确认"
REQUEST_CONFLICT = "请求标识已用于其他内容"
REVISION_CONFLICT = "这条记录已被更新，请查看最新内容"


def archive_availability() -> Availability:
    enabled = config.EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED
    return Availability(collection_enabled=enabled, child_collection_enabled=enabled and config.EYE_RECORDS_COLLECTION_ENABLED,
                        consent_version=ARCHIVE_CONSENT_VERSION)


def _from_child(child: Child) -> Member:
    return Member(id=child.id, kind="child", nickname=child.nickname, consent_version=child.consent_version,
                  consent_at=datetime.fromtimestamp(child.consent_at, UTC) if child.consent_at is not None else None)


def members(owner_id: str) -> Members:
    with db.transaction(write=False):
        return Members(items=[repository.self_member(owner_id), *map(_from_child, repository.list_children(owner_id))])


def enable_self(owner_id: str, form: EnableSelf) -> Member:
    if not config.EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED:
        raise ApplicationError(503, CLOSED)
    if form.consent_version != ARCHIVE_CONSENT_VERSION:
        raise ApplicationError(409, CONSENT_CHANGED)
    with db.transaction():
        return repository.enable_self(owner_id, form.nickname, ARCHIVE_CONSENT_VERSION)


def owned_member(owner_id: str, member_id: str) -> Member:
    if member_id == "self":
        member = repository.self_member(owner_id)
        if member.consent_at is not None:
            return member
    elif child := repository.get_child(owner_id, member_id):
        return _from_child(child)
    raise ApplicationError(404, MISSING)


def _selected(owner_id: str, member_id: str, record_ids: list[str]) -> dict[str, tuple[Record, bool]]:
    found = repository.records(owner_id, member_id, record_ids)
    if len(found) != len(set(record_ids)):
        raise ApplicationError(404, MISSING)
    return found


def owned_record(owner_id: str, member_id: str, record_id: str) -> tuple[Record, bool]:
    return _selected(owner_id, member_id, [record_id])[record_id]


def _check_writable(member: Member) -> None:
    flags = archive_availability()
    if not (flags.collection_enabled if member.kind == "self" else flags.child_collection_enabled):
        raise ApplicationError(503, CLOSED)
    if member.kind == "self" and member.consent_version != flags.consent_version:
        raise ApplicationError(409, CONSENT_CHANGED)


def _cursor_signature(owner_id: str, member_id: str, status: DateStatus, payload: bytes) -> bytes:
    scope = f"{owner_id}:{member_id}:{status}:".encode()
    return hmac.digest(repository.cursor_key(), scope + payload, "sha256")


def _encode_cursor(owner_id: str, member_id: str, status: DateStatus, record_id: str) -> str:
    payload = record_id.encode()
    signature = _cursor_signature(owner_id, member_id, status, payload)
    return base64.urlsafe_b64encode(signature + payload).decode().rstrip("=")


def _decode_cursor(owner_id: str, member_id: str, status: DateStatus, cursor: str) -> tuple[str, float, str]:
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        signature, payload = raw[:32], raw[32:]
        if len(raw) != 64 or not hmac.compare_digest(signature, _cursor_signature(owner_id, member_id, status, payload)):
            raise ValueError
        position = repository.timeline_position(owner_id, member_id, status, payload.decode("ascii"))
        if position is None:
            raise ValueError
    except (ValueError, TypeError):
        raise ApplicationError(422, "分页游标无效，请重新加载时间线") from None
    return position


def timeline(owner_id: str, member_id: str, status: DateStatus, limit: int, cursor: str | None) -> Timeline:
    with db.transaction(write=False):
        owned_member(owner_id, member_id)
        before = _decode_cursor(owner_id, member_id, status, cursor) if cursor is not None else None
        rows = repository.timeline(owner_id, member_id, status, limit + 1, before)
        next_cursor = _encode_cursor(owner_id, member_id, status, rows[limit - 1].id) if len(rows) > limit else None
    return Timeline(items=rows[:limit], next_cursor=next_cursor)


def _fingerprint(form: CreateRecord | CorrectRecord, data: RecordData, record_id: str | None) -> str:
    value = {
        "method": "PATCH" if isinstance(form, CorrectRecord) else "POST",
        "record_id": record_id,
        "expected_revision": getattr(form, "expected_revision", None),
        "data": data.model_dump(mode="json"),
    }
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _normalize_data(form: CreateRecord | CorrectRecord) -> RecordData:
    data = RecordData.model_validate(form.data.model_dump())
    data.measurements.sort(key=lambda item: (ORDERED_EYES.index(item.eye), ORDERED_METRICS.index(item.metric)))
    return data


def _validate_data(data: RecordData) -> None:
    if data.exam_time and data.exam_date is None:
        raise ApplicationError(422, "填写检查时间前须核对检查日期")
    if (data.project == "other") != (data.project_label is not None):
        raise ApplicationError(422, "其他项目须填写原件项目名称")
    if (data.correction and data.project != "acuity") or (data.cycloplegia and data.project != "refraction"):
        raise ApplicationError(422, "测量条件与检查项目不匹配")
    if data.measurements and (data.review == "laterality_conflict" or data.project == "other"):
        raise ApplicationError(422, "眼别冲突或其他项目仅保留原文")
    keys = set()
    lines = source_lines(data.source.text)
    metrics = ("sphere", "cylinder", "axis") if data.project == "refraction" else ("value",)
    for item in data.measurements:
        key = (item.eye, item.metric)
        if key in keys or item.metric not in metrics:
            raise ApplicationError(422, "请按检查项目逐眼填写，每个指标只录入一次")
        keys.add(key)
        if item.source_line is None:
            if data.review == "confirmed":
                raise ApplicationError(422, "已核对的数值须关联原文行")
        elif item.source_line > len(lines) or not lines[item.source_line - 1].strip():
            raise ApplicationError(422, "数值引用的原文行不存在或为空")


def _replay(owner_id: str, member_id: str, request_id: str, fingerprint: str) -> Record | None:
    saved = repository.request_result(owner_id, member_id, request_id)
    if saved is None:
        return None
    if saved["deleted"]:
        raise ApplicationError(404, MISSING)
    if saved["fingerprint"] != fingerprint:
        raise ApplicationError(409, REQUEST_CONFLICT)
    return owned_record(owner_id, member_id, saved["record_id"])[0]


def create_record(owner_id: str, member_id: str, form: CreateRecord) -> RecordResult:
    with db.transaction():
        member = owned_member(owner_id, member_id)
        _check_writable(member)
        data = _normalize_data(form)
        fingerprint = _fingerprint(form, data, None)
        if record := _replay(owner_id, member_id, form.request_id, fingerprint):
            return RecordResult(record=record)
        _validate_data(data)
        record = repository.add_record(owner_id, member_id, data)
        repository.record_request(owner_id, member_id, form.request_id, record.id, fingerprint)
    return RecordResult(record=record)


def detail(owner_id: str, member_id: str, record_id: str) -> RecordDetail:
    with db.transaction(write=False):
        owned_member(owner_id, member_id)
        record, shared = owned_record(owner_id, member_id, record_id)
        return RecordDetail(record=record, history=repository.history(record_id, shared=shared))


def correct_record(owner_id: str, member_id: str, record_id: str, form: CorrectRecord) -> RecordResult:
    with db.transaction():
        member = owned_member(owner_id, member_id)
        before, shared = owned_record(owner_id, member_id, record_id)
        _check_writable(member)
        data = _normalize_data(form)
        fingerprint = _fingerprint(form, data, record_id)
        if record := _replay(owner_id, member_id, form.request_id, fingerprint):
            return RecordResult(record=record)
        if before.revision != form.expected_revision:
            raise ApplicationError(409, REVISION_CONFLICT)
        if before.data.project != data.project:
            raise ApplicationError(422, "记录的检查项目不能修改")
        _validate_data(data)
        record = before if before.data == data else repository.update_record(owner_id, member_id, before, data, shared=shared)
        if record is None:
            raise ApplicationError(409, REVISION_CONFLICT)
        repository.record_request(owner_id, member_id, form.request_id, record.id, fingerprint)
    return RecordResult(record=record)


def delete_record(owner_id: str, member_id: str, record_id: str) -> None:
    with db.transaction():
        owned_member(owner_id, member_id)
        _, shared = owned_record(owner_id, member_id, record_id)
        repository.delete_record(owner_id, member_id, record_id, shared=shared)


def compare_records(owner_id: str, member_id: str, record_ids: list[str]) -> Comparison:
    with db.transaction(write=False):
        owned_member(owner_id, member_id)
        found = _selected(owner_id, member_id, record_ids)
        if len(found) != 2:
            raise ApplicationError(422, "请选择两条不同的检查记录")
        records = [found[record_id][0] for record_id in record_ids]
    return compare(records)


def archive_print_data(owner_id: str, member_id: str, record_ids: list[str]) -> PrintData:
    with db.transaction(write=False):
        member = owned_member(owner_id, member_id)
        found = _selected(owner_id, member_id, record_ids)
        if len(found) != len(record_ids):
            raise ApplicationError(422, "请选择 1 到 100 条不同的检查记录")
        records = [record for record, _ in found.values()]
    records.sort(key=lambda record: (record.data.exam_date or date.min, record.created_at, record.id), reverse=True)
    return PrintData(member=member, records=records)
