"""就医导航 HTTP 绑定：四个端点全部匿名可用，不读取任何登录态。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from . import service
from .schemas import CampusDetail, CampusSearch, Cities, Correction, CorrectionCreate

router = APIRouter(prefix="/care-nav", tags=["care-nav"])


@router.get("/cities", response_model=Cities)
def cities() -> Cities:
    return service.cities()


@router.get("/campuses", response_model=CampusSearch)
def search_campuses(
    city: Annotated[str, Query(min_length=1, max_length=60)],
    q: Annotated[str | None, Query(min_length=1, max_length=60)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CampusSearch:
    return service.search(city, q, limit, offset)


@router.get("/campuses/{campus_id}", response_model=CampusDetail)
def campus_detail(campus_id: str) -> CampusDetail:
    return service.detail(campus_id)


@router.post("/corrections", status_code=202, response_model=Correction)
def submit_correction(request: Request, body: CorrectionCreate) -> Correction:
    client = request.client.host if request.client else "unknown"
    return service.submit_correction(
        body.campus_id, body.field_key, body.suggested_text, body.source_url, client,
    )
