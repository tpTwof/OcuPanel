"""账户接口：注册、登录、登出与账号概览。

只做 HTTP 参数绑定与响应构造，业务在 service.py。患者自配模型的接口已下线。
"""

from typing import Any

from fastapi import APIRouter, Depends, Response

from common import deps as auth
from modules.user import service
from modules.user.schemas import LoginRequest, PasswordChangeRequest, ProfileUpdateRequest, RegisterRequest

router = APIRouter()


@router.post('/account/register')
async def register(body: RegisterRequest) -> dict[str, Any]:
    return await service.register(body)


@router.post('/account/login')
async def login(body: LoginRequest) -> dict[str, Any]:
    return await service.login(body)


@router.post('/account/logout')
async def logout(token: str = Depends(auth.raw_token)) -> dict[str, Any]:
    return await service.logout(token)


@router.get('/account/me')
async def me(user: auth.CurrentUser, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await service.me(user)


@router.patch('/account/me')
async def update_profile(body: ProfileUpdateRequest, user: auth.CurrentUser, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await service.update_profile(user, body)

#修改密码
@router.post('/account/password')
async def change_password(
    body: PasswordChangeRequest, user: auth.CurrentUser, token: str = Depends(auth.raw_token)
) -> dict[str, bool]:
    return await service.change_password(user, token, body)


@router.get('/account/usage')
async def usage(user: auth.CurrentUser) -> dict[str, Any]:
    return await service.usage(user)
