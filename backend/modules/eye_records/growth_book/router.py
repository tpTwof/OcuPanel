from typing import Annotated

from fastapi import APIRouter, Depends

from common.deps import CurrentUser, OptionalUser
from core import config
from core.exceptions import ApplicationError
from modules.user.models import User

from ..http import private_response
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
