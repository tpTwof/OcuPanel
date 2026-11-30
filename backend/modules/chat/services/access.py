"""患者会话归属、可写状态及授权后的字段验证。"""

from __future__ import annotations

import hmac
from typing import Any

from pydantic import BaseModel, ValidationError

from core.exceptions import ApplicationError
from modules.chat.repositories import sessions as sessions_repo
from modules.user.models import User


def _authorize(session_id: str, user: User | None, guest_key: str | None) -> dict[str, Any]:
    """确认这次请求可以访问该会话。

    登录用户按 user_id 认领，匿名会话按 guest_key 认领；两者都对不上就当作
    不存在，不区分"没有这个会话"和"这个会话不是你的"。
    """
    session = sessions_repo.get_session(session_id)
    if not session:
        raise ApplicationError(status_code=404, detail="记录不存在")
    owner = session.get("user_id")
    if owner:
        if not user or user["id"] != owner:
            raise ApplicationError(status_code=404, detail="记录不存在")
        return session
    if user or not guest_key:
        raise ApplicationError(status_code=404, detail="记录不存在")
    stored = sessions_repo.guest_key_hash_for_session(session_id)
    if not stored or not hmac.compare_digest(stored, sessions_repo.guest_key_hash(guest_key)):
        raise ApplicationError(status_code=404, detail="记录不存在")
    return session


def _ensure_writable(session: dict[str, Any]) -> dict[str, Any]:
    """归档会话只读：写内容必须先恢复。

    只在「写内容」路径调用；查看、导出、删除、恢复、改名、置顶都不经过这里。
    与 `_authorize` 串接使用，保证顺序是「先归属 → 再状态 → 再字段」。
    """
    if session.get("archived_at"):
        raise ApplicationError(status_code=409, detail="请先恢复归档对话")
    return session


def _identity_key(user: User | None, guest_key: str | None) -> dict[str, str]:
    """游标用的匿名身份键；对象端点已由 _authorize 确认过归属，这里不抛 401。"""
    if user:
        return {"user": user["id"]}
    if guest_key:
        return {"guest": sessions_repo.guest_key_hash(guest_key)}
    return {}


def _collection_identity(user: User | None, guest_key: str | None
                         ) -> tuple[dict[str, str], str | None, str | None]:
    """集合端点：缺凭据才是 401。返回游标键与 repo 用的身份参数。"""
    if user:
        return {"user": user["id"]}, user["id"], None
    if guest_key:
        digest = sessions_repo.guest_key_hash(guest_key)
        return {"guest": digest}, None, digest
    raise ApplicationError(status_code=401, detail="未登录")


def _validated(model: type[BaseModel], raw: dict[str, Any]) -> Any:
    """先归属、再状态、最后才校验字段；422 不回显输入，避免泄漏患者原文。"""
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        detail = [
            {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
            for item in exc.errors()
        ]
        raise ApplicationError(status_code=422, detail=detail) from None
