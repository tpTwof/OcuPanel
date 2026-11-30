"""门诊宣教 HTTP 绑定：机构侧 Bearer 门店隔离，患者扫码侧匿名只读。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

from common import deps as auth

from . import service
from .schemas import (
    CreateGuide, Guide, PatchGuide, PublicGuide, PublishGuide, Stats,
    VersionList, WithdrawGuide, WithdrawResult,
)


class StoreScopedRoute(APIRoute):
    """先归属、后字段：跨店对象在 Pydantic 校验请求体之前就得到 404。"""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def scope_first(request: Request) -> Response:
            if "/public/" not in request.url.path:
                user = await auth.optional_user(request.headers.get("Authorization"))
                if user is not None:  # 缺凭据/失效交给 CurrentUser 统一抛 401
                    guide_id = request.path_params.get("guide_id")
                    if guide_id is not None:
                        await run_in_threadpool(service.require_guide, user["id"], guide_id)
                    store_id = request.path_params.get("store_id")
                    if store_id is not None:
                        await run_in_threadpool(service.require_store, user["id"], store_id)
            return await handle(request)

        return scope_first


router = APIRouter(prefix="/clinic-guide", tags=["clinic-guide"], route_class=StoreScopedRoute)


@router.post("/stores/{store_id}/guides", status_code=201, response_model=Guide)
def create_guide(store_id: str, user: auth.CurrentUser, form: CreateGuide) -> Guide:
    return service.create_guide(user["id"], store_id, form)


@router.patch("/guides/{guide_id}", response_model=Guide)
def patch_guide(guide_id: str, user: auth.CurrentUser, form: PatchGuide) -> Guide:
    return service.patch_guide(user["id"], guide_id, form)


@router.post("/guides/{guide_id}/publish", response_model=Guide)
def publish_guide(guide_id: str, user: auth.CurrentUser, form: PublishGuide) -> Guide:
    return service.publish_guide(user["id"], guide_id, form)


@router.post("/guides/{guide_id}/withdraw", response_model=WithdrawResult)
def withdraw_guide(guide_id: str, user: auth.CurrentUser, form: WithdrawGuide) -> WithdrawResult:
    return service.withdraw_guide(user["id"], guide_id, form)


@router.get("/guides/{guide_id}/versions", response_model=VersionList)
def list_versions(
    guide_id: str, user: auth.CurrentUser,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> VersionList:
    return service.versions(user["id"], guide_id, limit, offset)


@router.get("/public/{guide_code}", response_model=PublicGuide)
def public_guide(guide_code: str) -> PublicGuide:
    # 不声明任何鉴权依赖：携带失效令牌也按公开只读处理，不抛 401。
    return service.public_guide(guide_code)


@router.get("/stores/{store_id}/stats", response_model=Stats)
def store_stats(store_id: str, user: auth.CurrentUser) -> Stats:
    return service.stats(user["id"], store_id)
