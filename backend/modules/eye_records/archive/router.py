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
router = APIRouter(prefix=PATH, tags=["eye-health-archive"])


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


@router.get("/availability")
def availability() -> Availability:
    return service.archive_availability()


@router.get("/members")
def members(user: CurrentUser) -> Members:
    return service.members(user["id"])


@router.put("/members/self")
def enable_self(user: CurrentUser, form: EnableSelf) -> MemberResult:
    return MemberResult(member=service.enable_self(user["id"], form))


@router.get("/members/{member_id}/records")
def timeline(owner_id: MemberOwner, member_id: str, date_status: DateStatus = "dated",
             limit: Annotated[int, Query(ge=1, le=100)] = 20,
             cursor: Annotated[str | None, Query(max_length=256)] = None) -> Timeline:
    return service.timeline(owner_id, member_id, date_status, limit, cursor)


@router.post("/members/{member_id}/records", status_code=201)
def create_record(owner_id: MemberOwner, member_id: str, form: CreateRecord) -> RecordResult:
    return service.create_record(owner_id, member_id, form)


@router.get("/members/{member_id}/records/{record_id}")
def detail(owner_id: MemberOwner, member_id: str, record_id: str) -> RecordDetail:
    return service.detail(owner_id, member_id, record_id)


@router.patch("/members/{member_id}/records/{record_id}")
def correct_record(owner_id: RecordOwner, member_id: str, record_id: str, form: CorrectRecord) -> RecordResult:
    return service.correct_record(owner_id, member_id, record_id, form)


@router.delete("/members/{member_id}/records/{record_id}", status_code=204)
def delete_record(owner_id: MemberOwner, member_id: str, record_id: str) -> None:
    service.delete_record(owner_id, member_id, record_id)


@router.post("/members/{member_id}/compare")
def compare_records(owner_id: MemberOwner, member_id: str, form: CompareSelection) -> Comparison:
    return service.compare_records(owner_id, member_id, form.record_ids)


@router.post("/members/{member_id}/print")
def print_records(owner_id: MemberOwner, member_id: str, form: PrintSelection) -> PrintData:
    return service.archive_print_data(owner_id, member_id, form.record_ids)
