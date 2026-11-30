from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response

from common.deps import CurrentUser
from core.exceptions import ApplicationError

from ..http import private_response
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


router = APIRouter(
    prefix="/child-vision", tags=["child-vision"], dependencies=[Depends(private_response)],
)


def _check_idempotency_header(request_key: str | None, body_key: str) -> None:
    if request_key is not None and request_key != body_key:
        raise ApplicationError(422, "Idempotency-Key 与请求正文不一致")


@router.get("/availability")
def plan_availability() -> AvailabilityOut:
    return service.availability()


@router.get("/rules")
def rules() -> RulesOut:
    return service.rules()


@router.get("/children/{child_id}/plans")
def list_plans(user: CurrentUser, child_id: str, status: str | None = None) -> PlanListOut:
    return service.list_plans(user["id"], child_id, status)


@router.post("/children/{child_id}/plans", status_code=201)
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


@router.get("/plans/{plan_id}")
def plan_details(user: CurrentUser, plan_id: str) -> PlanOut:
    return service.plan_details(user["id"], plan_id)


@router.patch("/plans/{plan_id}")
def patch_plan(user: CurrentUser, plan_id: str, form: PatchPlan) -> PlanOut:
    return service.patch_plan(user["id"], plan_id, form)


@router.delete("/plans/{plan_id}", status_code=204)
def delete_plan(user: CurrentUser, plan_id: str) -> None:
    service.delete_plan(user["id"], plan_id)


@router.post("/plans/{plan_id}/milestones/{milestone_id}/complete")
def complete_milestone(
    user: CurrentUser, plan_id: str, milestone_id: str, form: CompleteMilestone,
) -> PlanOut:
    return service.complete_milestone(user["id"], plan_id, milestone_id, form)


@router.post("/plans/{plan_id}/milestones/{milestone_id}/skip")
def skip_milestone(
    user: CurrentUser, plan_id: str, milestone_id: str, form: SkipMilestone,
) -> PlanOut:
    return service.skip_milestone(user["id"], plan_id, milestone_id, form)


@router.post("/plans/{plan_id}/replan")
def replan(
    user: CurrentUser,
    plan_id: str,
    form: Replan,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PlanOut:
    _check_idempotency_header(idempotency_key, form.request_id)
    return service.replan(user["id"], plan_id, form)


@router.post("/plans/{plan_id}/print")
def print_data(
    user: CurrentUser, plan_id: str, form: PrintRequest | None = None,
) -> PrintOut:
    return service.print_data(user["id"], plan_id, form or PrintRequest())


@router.get("/reminders")
def reminders(
    user: CurrentUser,
    window_days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> ReminderListOut:
    return service.reminders(user["id"], window_days)
