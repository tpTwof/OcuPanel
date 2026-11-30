"""患者问询对外入口及公开规则指引。"""

from __future__ import annotations

from typing import Any

from modules.chat.utils.safety_rules import (
    EMERGENCY_GUIDE,
    RULE_VERSION,
    rule_catalog as _rule_catalog,
)

from modules.chat.services.access import (
    _authorize as _authorize,
    _ensure_writable as _ensure_writable,
    _identity_key as _identity_key,
    _collection_identity as _collection_identity,
    _validated as _validated,
)
from modules.chat.services.assessment import _now_iso as _now_iso
from modules.chat.services.disclosure import (
    AI_DISCLOSURE as AI_DISCLOSURE,
    PLATFORM_LIMITS as PLATFORM_LIMITS,
)
from modules.chat.services.records import (
    add_material as add_material,
    add_reminder as add_reminder,
    summary as summary,
    personal_records as personal_records,
)
from modules.chat.services.sessions import (
    create_dialogue as create_dialogue,
    start as start,
    continue_session as continue_session,
    create as create,
)
from modules.chat.services.turns import (
    submit_message as submit_message,
    check_message_access as check_message_access,
    cancel_turn as cancel_turn,
    check_access as check_access,
    submit as submit,
)


EXPORT_SCHEMA_VERSION = 1


def safety_guide() -> dict[str, Any]:
    """首屏急症清单：不依赖登录、模型、检索，前端可缓存成本地内容。"""
    return {
        "guide": [dict(item) for item in EMERGENCY_GUIDE],
        "rules_version": RULE_VERSION,
        "disclosure": AI_DISCLOSURE,
        "limits": list(PLATFORM_LIMITS),
        "escalation_note": (
            "出现上面任何一条，直接去眼科急诊或综合医院急诊；"
            "无法判断时按最保守的方向处理，不要等线上结果。"
        ),
    }


def rule_catalog() -> dict[str, Any]:
    """规则清单：供发布审核核对 ID、版本与来源。"""
    return {"version": RULE_VERSION, "rules": _rule_catalog()}
