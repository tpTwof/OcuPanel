"""登录态依赖：从请求头取 token，解析出当前用户。

token 的存储、签发与校验在 `modules/user/sessions.py`；这里只做 FastAPI 依赖，
不放存储实现。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException

from modules.user import sessions
from modules.user.models import User


async def current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    """依赖注入：`user: dict = Depends(current_user)`。

    用 401 而不是 403 —— 前端据此统一跳登录页，不需要区分「没登录」和「没权限」。
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="未登录")
    user = sessions.user_from_token(authorization[7:].strip())
    if not user:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def optional_user(
    authorization: Annotated[str | None, Header()] = None,
) -> User | None:
    """可选登录态：急症入口与匿名问询不需要账号。

    token 缺失或过期都返回 None，不抛 401——急症指引不能因为登录状态而不可用。
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return sessions.user_from_token(authorization[7:].strip())


OptionalUser = Annotated[User | None, Depends(optional_user)]


async def raw_token(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="未登录")
    return authorization[7:].strip()
