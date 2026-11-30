from typing import Annotated

from fastapi import APIRouter, Depends, Response

from common.deps import CurrentUser, OptionalUser
from core import config
from core.exceptions import ApplicationError
from modules.user.models import User

from . import service
from .schemas import (
    Child,
    ChildOverview,
    ChildRecords,
    CreateChild,
    CreateExam,
    Exam,
    ExamPatch,
    RecordSelection,
    SummaryOut,
    SummaryRequest,
)


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/eye-records", tags=["eye-records"], dependencies=[Depends(private_response)],
)


def account(user: OptionalUser) -> User:
    if user is None:
        raise ApplicationError(404, "成长册不存在")
    return user


ArchiveAccount = Annotated[User, Depends(account)]


@router.get("/availability")
def availability() -> dict[str, bool]:
    return {"collection_enabled": config.EYE_RECORDS_COLLECTION_ENABLED}


@router.get("/children")
def list_children(user: CurrentUser) -> list[Child]:
    return service.list_children(user["id"])


@router.post("/children", status_code=201)
def create_child(user: CurrentUser, form: CreateChild) -> Child:
    return service.create_child(user["id"], form)


# 必须声明在 `/children/{child_id}` 之前：child_id 没有 pattern 约束，FastAPI 按
# 声明顺序匹配，放在后面会被当成 child_id="overview" 捕获并返回「成长册不存在」。
@router.get("/children/overview")
def children_overview(user: ArchiveAccount) -> list[ChildOverview]:
    return service.children_overview(user["id"])


@router.get("/children/{child_id}")
def get_child(user: ArchiveAccount, child_id: str) -> ChildRecords:
    return service.child_records(user["id"], child_id)


@router.delete("/children/{child_id}", status_code=204)
def delete_child(user: ArchiveAccount, child_id: str) -> None:
    service.delete_child(user["id"], child_id)


@router.post("/children/{child_id}/exams", status_code=201)
def create_exam(user: ArchiveAccount, child_id: str, form: CreateExam) -> Exam:
    return service.create_exam(user["id"], child_id, form)


@router.patch("/children/{child_id}/exams/{exam_id}")
def patch_exam(user: ArchiveAccount, child_id: str, exam_id: str, form: ExamPatch) -> Exam:
    return service.patch_exam(user["id"], child_id, exam_id, form)


@router.delete("/children/{child_id}/exams/{exam_id}", status_code=204)
def delete_exam(user: ArchiveAccount, child_id: str, exam_id: str) -> None:
    service.delete_exam(user["id"], child_id, exam_id)


@router.post("/children/{child_id}/summary")
def create_summary(user: ArchiveAccount, child_id: str, form: SummaryRequest) -> SummaryOut:
    return service.build_summary(user["id"], child_id, form)


@router.post("/children/{child_id}/print")
def select_print_records(user: ArchiveAccount, child_id: str, form: RecordSelection) -> ChildRecords:
    return service.child_records(user["id"], child_id, form.record_ids)

# ---------------------------------------------------------------------------
# 儿童视力随访计划（原 modules/child_vision/router.py）
# ---------------------------------------------------------------------------

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response

from common.deps import CurrentUser
from core.exceptions import ApplicationError

from . import service
from .schemas import (
    AvailabilityOut,
    CompleteMilestone,
    CreatePlan,
    PatchPlan,
    PlanListOut,
    PlanOut,
    PrintOut,
    PrintRequest,
    ReminderListOut,
    Replan,
    RulesOut,
    SkipMilestone,
)


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


plan_router = APIRouter(
    prefix="/child-vision", tags=["child-vision"], dependencies=[Depends(private_response)],
)


def _check_idempotency_header(request_key: str | None, body_key: str) -> None:
    if request_key is not None and request_key != body_key:
        raise ApplicationError(422, "Idempotency-Key 与请求正文不一致")


@plan_router.get("/availability")
def plan_availability() -> AvailabilityOut:
    return service.availability()


@plan_router.get("/rules")
def rules() -> RulesOut:
    return service.rules()


@plan_router.get("/children/{child_id}/plans")
def list_plans(user: CurrentUser, child_id: str, status: str | None = None) -> PlanListOut:
    return service.list_plans(user["id"], child_id, status)


@plan_router.post("/children/{child_id}/plans", status_code=201)
def create_plan(
    user: CurrentUser,
    child_id: str,
    form: CreatePlan,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PlanOut:
    _check_idempotency_header(idempotency_key, form.request_id)
    plan, created = service.create_plan(user["id"], child_id, form)
    if created:
        response.headers["Location"] = f"/api/child-vision/plans/{plan.id}"
    else:
        response.status_code = 200
    return plan


@plan_router.get("/plans/{plan_id}")
def plan_details(user: CurrentUser, plan_id: str) -> PlanOut:
    return service.plan_details(user["id"], plan_id)


@plan_router.patch("/plans/{plan_id}")
def patch_plan(user: CurrentUser, plan_id: str, form: PatchPlan) -> PlanOut:
    return service.patch_plan(user["id"], plan_id, form)


@plan_router.delete("/plans/{plan_id}", status_code=204)
def delete_plan(user: CurrentUser, plan_id: str) -> None:
    service.delete_plan(user["id"], plan_id)


@plan_router.post("/plans/{plan_id}/milestones/{milestone_id}/complete")
def complete_milestone(
    user: CurrentUser, plan_id: str, milestone_id: str, form: CompleteMilestone,
) -> PlanOut:
    return service.complete_milestone(user["id"], plan_id, milestone_id, form)


@plan_router.post("/plans/{plan_id}/milestones/{milestone_id}/skip")
def skip_milestone(
    user: CurrentUser, plan_id: str, milestone_id: str, form: SkipMilestone,
) -> PlanOut:
    return service.skip_milestone(user["id"], plan_id, milestone_id, form)


@plan_router.post("/plans/{plan_id}/replan")
def replan(
    user: CurrentUser,
    plan_id: str,
    form: Replan,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PlanOut:
    _check_idempotency_header(idempotency_key, form.request_id)
    return service.replan(user["id"], plan_id, form)


@plan_router.post("/plans/{plan_id}/print")
def print_data(
    user: CurrentUser, plan_id: str, form: PrintRequest | None = None,
) -> PrintOut:
    return service.print_data(user["id"], plan_id, form or PrintRequest())


@plan_router.get("/reminders")
def reminders(
    user: CurrentUser,
    window_days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> ReminderListOut:
    return service.reminders(user["id"], window_days)

# ---------------------------------------------------------------------------
# 眼健康档案（原 modules/eye_records/archive_router.py）
# ---------------------------------------------------------------------------

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from common.deps import CurrentUser, OptionalUser
from core.exceptions import ApplicationError

from . import service
from .schemas import (
    Availability, CompareSelection, Comparison, CorrectRecord, CreateRecord, DateStatus, EnableSelf, MemberResult,
    Members, PrintData, PrintSelection, RecordDetail, RecordResult, Timeline,
)

PATH = "/eye-records/archive"
archive_router = APIRouter(prefix=PATH, tags=["eye-health-archive"])


def _member_owner(user: OptionalUser, member_id: str) -> str:
    if user is None:
        raise ApplicationError(404, service.MISSING)
    service.owned_member(user["id"], member_id)
    return user["id"]


MemberOwner = Annotated[str, Depends(_member_owner)]


def _record_owner(owner_id: MemberOwner, member_id: str, record_id: str) -> str:
    service.owned_record(owner_id, member_id, record_id)
    return owner_id


RecordOwner = Annotated[str, Depends(_record_owner)]


@archive_router.get("/availability")
def availability() -> Availability:
    return service.archive_availability()


@archive_router.get("/members")
def members(user: CurrentUser) -> Members:
    return service.members(user["id"])


@archive_router.put("/members/self")
def enable_self(user: CurrentUser, form: EnableSelf) -> MemberResult:
    return MemberResult(member=service.enable_self(user["id"], form))


@archive_router.get("/members/{member_id}/records")
def timeline(owner_id: MemberOwner, member_id: str, date_status: DateStatus = "dated",
             limit: Annotated[int, Query(ge=1, le=100)] = 20,
             cursor: Annotated[str | None, Query(max_length=256)] = None) -> Timeline:
    return service.timeline(owner_id, member_id, date_status, limit, cursor)


@archive_router.post("/members/{member_id}/records", status_code=201)
def create_record(owner_id: MemberOwner, member_id: str, form: CreateRecord) -> RecordResult:
    return service.create_record(owner_id, member_id, form)


@archive_router.get("/members/{member_id}/records/{record_id}")
def detail(owner_id: MemberOwner, member_id: str, record_id: str) -> RecordDetail:
    return service.detail(owner_id, member_id, record_id)


@archive_router.patch("/members/{member_id}/records/{record_id}")
def correct_record(owner_id: RecordOwner, member_id: str, record_id: str, form: CorrectRecord) -> RecordResult:
    return service.correct_record(owner_id, member_id, record_id, form)


@archive_router.delete("/members/{member_id}/records/{record_id}", status_code=204)
def delete_record(owner_id: MemberOwner, member_id: str, record_id: str) -> None:
    service.delete_record(owner_id, member_id, record_id)


@archive_router.post("/members/{member_id}/compare")
def compare_records(owner_id: MemberOwner, member_id: str, form: CompareSelection) -> Comparison:
    return service.compare_records(owner_id, member_id, form.record_ids)


@archive_router.post("/members/{member_id}/print")
def print_records(owner_id: MemberOwner, member_id: str, form: PrintSelection) -> PrintData:
    return service.archive_print_data(owner_id, member_id, form.record_ids)
