"""分页游标编解码：把身份、资源/筛选条件和锚点绑成一个不透明串。

服务进程内生成 HMAC 密钥：游标只在本次进程有效，跨进程或篡改都返回 422，
因此不能拿它去读另一身份或另一组条件的结果。

放 `common/` 而不是某个业务模块：游标只跟"分页"这件事有关，任何模块都可能用到。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any

from core.exceptions import ApplicationError

_KEY = secrets.token_bytes(32)


def encode(kind: str, identity: dict[str, str], conditions: dict[str, Any],
           anchor: Any) -> str:
    raw = json.dumps(
        {"k": kind, "i": identity, "c": conditions, "a": anchor},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    mac = hmac.new(_KEY, raw, hashlib.sha256).hexdigest().encode("ascii")
    return base64.urlsafe_b64encode(raw + b"." + mac).decode("ascii").rstrip("=")


def decode(token: str, kind: str, identity: dict[str, str],
           conditions: dict[str, Any]) -> Any:
    """解出锚点；任何篡改、身份/条件混用或格式错误都当作无效游标。"""
    try:
        padded = token + "=" * (-len(token) % 4)
        raw, mac = base64.urlsafe_b64decode(padded).rsplit(b".", 1)
        expected = hmac.new(_KEY, raw, hashlib.sha256).hexdigest().encode("ascii")
        if not hmac.compare_digest(mac, expected):
            raise ValueError
        data = json.loads(raw)
        if data["k"] != kind or data["i"] != identity or data["c"] != conditions:
            raise ValueError
        return data["a"]
    except Exception:
        raise ApplicationError(status_code=422, detail="游标无效") from None
