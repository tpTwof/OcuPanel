"""账户业务：注册、登录、登出与账号概览。

账号只承担两件事：身份与历史归属。模型调用由平台统一配置，患者不需要、
也不能在这里填写任何模型凭据。
"""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any

from starlette.concurrency import run_in_threadpool

from core import config
from core.exceptions import ApplicationError
from modules.chat import repository as chat_repository
from modules.user import repository, sessions
from modules.user.avatars import normalize_avatar
from modules.user.models import User
from modules.user.schemas import LoginRequest, PasswordChangeRequest, ProfileUpdateRequest, RegisterRequest


async def register(body: RegisterRequest) -> dict[str, Any]:
    try:
        user = await run_in_threadpool(
            repository.create_user, body.username, body.password, body.display_name.strip()
        )
    except ValueError as exc:
        raise ApplicationError(status_code=400, detail=str(exc)) from exc
    return {"user": user, "token": await run_in_threadpool(sessions.issue_token, user["id"])}


async def login(body: LoginRequest) -> dict[str, Any]:
    result = await run_in_threadpool(repository.login, body.username, body.password)
    if not result:
        # 不区分「用户不存在」和「密码错误」，避免用户名枚举
        raise ApplicationError(status_code=401, detail="用户名或密码错误")
    return result


async def logout(token: str) -> dict[str, Any]:
    await run_in_threadpool(sessions.revoke_token, token)
    return {"ok": True}


async def me(user: User) -> dict[str, Any]:
    """当前账号。`model_configured` 只说明平台是否配好模型，不涉及任何凭据。"""
    profile = await run_in_threadpool(repository.get_profile, user["id"])
    return {"user": _public_profile(profile),
            "model_configured": bool(config.PLATFORM_LLM_API_KEY)}


def _public_profile(profile: dict[str, Any] | None) -> dict[str, Any]:
    if profile is None:
        raise ApplicationError(status_code=401, detail="登录已过期，请重新登录")
    avatar = profile["avatar"]
    return {
        **profile,
        "avatar": f"data:image/webp;base64,{base64.b64encode(avatar).decode('ascii')}" if avatar else None,
    }


def _update_profile(user_id: str, body: ProfileUpdateRequest) -> dict[str, Any]:
    display_name = body.display_name.strip() if body.display_name is not None else None
    update_avatar = "avatar" in body.model_fields_set
    if display_name is None and not update_avatar:
        raise ApplicationError(status_code=400, detail="请填写昵称或选择头像")
    avatar = normalize_avatar(body.avatar) if body.avatar is not None else None
    profile = repository.update_profile(user_id, display_name, update_avatar=update_avatar, avatar=avatar)
    return {"user": _public_profile(profile)}


async def update_profile(user: User, body: ProfileUpdateRequest) -> dict[str, Any]:
    return await run_in_threadpool(_update_profile, user["id"], body)


def _change_password(user_id: str, token: str, body: PasswordChangeRequest) -> None:
    current_password = body.current_password.get_secret_value()
    new_password = body.new_password.get_secret_value()
    previous = repository.verify_current_password(user_id, current_password)
    if not previous:
        raise ApplicationError(status_code=400, detail="当前密码不正确")
    if current_password == new_password:
        raise ApplicationError(status_code=400, detail="新密码需与当前密码不同")
    result = repository.change_password(user_id, token, previous, new_password)
    if result == "expired":
        raise ApplicationError(status_code=401, detail="登录已过期，请重新登录")
    if result == "conflict":
        raise ApplicationError(status_code=409, detail="密码已更新，请用最新密码重试")


async def change_password(user: User, token: str, body: PasswordChangeRequest) -> dict[str, bool]:
    await run_in_threadpool(_change_password, user["id"], token, body)
    return {"ok": True}


async def usage(user: User) -> dict[str, Any]:
    """账号概览：问询次数与最近一次时间。费用与调用明细不在患者端展示。"""
    stats = await run_in_threadpool(chat_repository.session_count, user["id"])
    last = stats.get("last_at")
    return {
        "care_sessions": stats.get("total", 0),
        "last_session_at": (
            datetime.fromtimestamp(last).isoformat(timespec="seconds") if last else None
        ),
    }
