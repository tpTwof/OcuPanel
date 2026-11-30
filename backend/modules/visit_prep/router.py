from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

from common.deps import optional_user
from core.exceptions import ApplicationError

from . import service
from .schemas import CreateSheet, ObjectId, SheetDetails, SheetPage, UpdateSheet


class AccountSheetRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def account_first(request: Request) -> Response:
            user = await optional_user(request.headers.get("Authorization"))
            sheet_id = request.path_params.get("sheet_id")
            if sheet_id is not None:
                if user is None:
                    raise ApplicationError(404, "准备单不存在")
                await run_in_threadpool(service.require_sheet, user["id"], sheet_id)
            if user is None:
                raise ApplicationError(401, "请登录后查看或保存账号准备单")
            request.state.visit_prep_user_id = user["id"]
            return await handle(request)

        return account_first


router = APIRouter(prefix="/visit-prep", tags=["visit-prep"], route_class=AccountSheetRoute)


@router.get("/sheets")
def list_sheets(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
) -> SheetPage:
    return service.list_sheets(request.state.visit_prep_user_id, limit, cursor)


@router.post("/sheets", status_code=201, responses={200: {"model": SheetDetails}})
def create_sheet(
    request: Request, response: Response, form: CreateSheet,
    request_key: Annotated[ObjectId, Header(alias="Idempotency-Key")],
) -> SheetDetails:
    sheet, created = service.create_sheet(request.state.visit_prep_user_id, request_key, form)
    if created:
        response.headers["Location"] = f"/api/visit-prep/sheets/{sheet.id}"
    else:
        response.status_code = 200
    return sheet


@router.get("/sheets/{sheet_id}")
def get_sheet(request: Request, sheet_id: str) -> SheetDetails:
    return service.details(service.require_sheet(request.state.visit_prep_user_id, sheet_id))


@router.put("/sheets/{sheet_id}")
def update_sheet(request: Request, sheet_id: str, form: UpdateSheet) -> SheetDetails:
    return service.update_sheet(request.state.visit_prep_user_id, sheet_id, form)


@router.delete("/sheets/{sheet_id}", status_code=204)
def delete_sheet(request: Request, sheet_id: str, expected_revision: Annotated[int, Query(ge=1)]) -> None:
    service.delete_sheet(request.state.visit_prep_user_id, sheet_id, expected_revision)
