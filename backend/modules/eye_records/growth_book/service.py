from datetime import date

from pydantic import ValidationError

from core import config, db
from core.exceptions import ApplicationError

from ..archive import repository as archive_repository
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
        previous = archive_repository.request_result(owner_id, child.id, form.request_id, channel="growth")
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
        if not archive_repository.delete_shared_exam(child.id, exam_id):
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

        updated = archive_repository.update_shared_exam(child.id, current, fields, db.now())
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
