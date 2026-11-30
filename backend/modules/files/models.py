"""附件模块的领域类型。

`Identity` 描述"这次请求凭什么身份访问"：登录用户或匿名患者密钥的哈希。
它跨 router / service / repository 传递，所以放在 models 而不是某一层里。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Identity:
    """附件访问身份：二选一，两者都为空表示未认证。"""

    user_id: str | None
    guest_hash: str | None
