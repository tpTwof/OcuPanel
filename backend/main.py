"""应用组装：中间件、路由注册、生命周期与前端托管。

这里是唯一的「线束」层：只负责把各业务模块拼起来，不含任何业务逻辑。
业务实现分别位于 core（配置/路径/错误）、common（公共依赖）与 modules（业务功能）。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from common.deps import current_user
from core import config
from core import db
from core.exceptions import ApplicationError
from database import init_db
from modules.care_nav.router import router as care_nav_router
from modules.clinic_guide.router import router as clinic_guide_router
from modules.conversation.router import router as conversation_router
from modules.files import service as files_service
from modules.files.router import router as files_router
from modules.eye_records.archive.router import PATH as eye_archive_path, router as eye_archive_router
from modules.eye_records.follow_up import repository as eye_follow_up_repository
from modules.eye_records.follow_up.router import router as eye_follow_up_router
from modules.eye_records.growth_book.router import router as eye_growth_book_router
from modules.chat import repository as chat_repository
from modules.chat.router import router as chat_router
from modules.knowledge.service import patient_education_lifespan
from modules.user import sessions
from modules.user.router import router as account_router
from modules.visit_prep import repository as visit_prep_repository
from modules.visit_prep.router import router as visit_prep_router

load_dotenv()
config.apply_hf_endpoint()

logger = logging.getLogger("uvicorn")
EYE_ARCHIVE_PREFIX = f"/api{eye_archive_path}"


def is_eye_archive_path(path: str) -> bool:
    return path == EYE_ARCHIVE_PREFIX or path.startswith(f"{EYE_ARCHIVE_PREFIX}/")


@asynccontextmanager
async def setup_cache(app: FastAPI) -> AsyncIterator[None]:
    init_db()
    removed_files = files_service.purge_expired()
    removed_sessions = sessions.purge_expired()
    removed_guests = chat_repository.purge_guest_sessions(config.PATIENT_GUEST_RETENTION_DAYS)
    visit_prep_repository.expire_creations(db.now())
    eye_follow_up_repository.expire_requests(db.now())
    logger.info(
        "SQLite ready at %s（清理过期登录态 %d 条，过期匿名记录 %d 条）",
        db.DB_PATH, removed_sessions, removed_guests,
    )
    logger.info("文件附件启动清理 %d 条", removed_files)
    if not config.PLATFORM_LLM_API_KEY:
        logger.warning("未配置平台模型（PLATFORM_LLM_API_KEY）：聊天生成不可用。")

    try:
        async with patient_education_lifespan():
            yield
    finally:
        logger.info("Shutting down.")


app = FastAPI(
    title="OcuPanel API",
    description="面向已登录用户的在线 AI 眼科自助指引",
    version="2.0.0",
    lifespan=setup_cache,
)


@app.exception_handler(ApplicationError)
async def handle_application_error(request: Request, exc: ApplicationError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic 的 input 和 ctx 可能含病历原文、登录凭据或匿名密钥。
    private_archive = is_eye_archive_path(request.url.path)
    errors = []
    for error in exc.errors():
        length = 1 if private_archive and error["type"] == "extra_forbidden" else 2
        errors.append({"loc": error["loc"][:length], "msg": error["msg"], "type": error["type"]})
    return JSONResponse(status_code=422, content={"detail": errors})


# CORS：单服务模式下页面与 API 同源，不触发跨域；
# 只有 Vite 开发服务器（默认 5500）需要放行。
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(account_router, prefix="/api")
for router in (
    chat_router,
    conversation_router,
    eye_growth_book_router,
    eye_archive_router,
    eye_follow_up_router,
    visit_prep_router,
    care_nav_router,
    clinic_guide_router,
    files_router,
):
    app.include_router(router, prefix="/api", dependencies=[Depends(current_user)])


@app.middleware("http")
async def visit_prep_cache_control(request: Request, call_next):
    if not request.url.path.startswith("/api/visit-prep/"):
        return await call_next(request)
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error("visit_prep_request_failed error_type=%s", type(exc).__name__)
        response = JSONResponse(status_code=500, content={"detail": "暂时无法处理准备单，请重试"})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def eye_archive_cache_control(request: Request, call_next):
    if not is_eye_archive_path(request.url.path):
        return await call_next(request)
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error("eye_archive_request_failed method=%s error_type=%s", request.method, type(exc).__name__)
        response = JSONResponse(status_code=500, content={"detail": "暂时无法处理档案，请重试"})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def extension_private_cache_control(request: Request, call_next):
    path = request.url.path
    private = path.startswith(("/api/files/", "/api/patient/", "/api/account/")) or (
        path.startswith("/api/clinic-guide/") and not path.startswith("/api/clinic-guide/public/")
    )
    if not private:
        return await call_next(request)
    response = await call_next(request)
    if "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    if path.startswith("/api/files/attachments/") and path.endswith("/content"):
        response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/healthz", include_in_schema=False)
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})


# 已下线的接口统一回 410：旧客户端能立刻看出"这个功能没了"，而不是收到一个
# 会被前端当成临时故障的 404/405。真实路由先注册，所以不影响现有接口。
@app.api_route(
    "/api/{rest:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def retired_api(rest: str) -> JSONResponse:
    raise HTTPException(
        status_code=410,
        detail=(
            f"/api/{rest} 已下线。患者在 /api/patient/sessions/{{session_id}}/messages 继续对话，"
            "历史记录见 /api/patient/sessions。"
        ),
    )


# ---------------------------------------------------------------------------
# 前端托管：存在构建产物时，FastAPI 直接提供页面，实现单服务一键启动
# ---------------------------------------------------------------------------
FRONTEND_DIST = config.FRONTEND_DIST
FRONTEND_INDEX = FRONTEND_DIST / "index.html"


def _mount_frontend() -> bool:
    if not FRONTEND_INDEX.is_file():
        logger.info(
            "Frontend build not found at %s - running in API-only mode. "
            "Run `npm run build` in frontend/ to enable single-server mode.",
            FRONTEND_DIST,
        )
        return False

    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        relative = Path(full_path)
        if full_path and not relative.anchor and ".." not in relative.parts:
            candidate = (FRONTEND_DIST / relative).resolve()
            if candidate.is_relative_to(FRONTEND_DIST.resolve()) and candidate.is_file():
                return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_INDEX))

    logger.info("Serving frontend build from %s", FRONTEND_DIST)
    return True


_mount_frontend()


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=config.HOST,
        port=config.PORT,
        reload=config.RELOAD,
    )
