"""建库编排：按依赖顺序调用各模块的 `init_schema`。

只在启动（`main.py`）与测试里用。`core.db` 只提供连接与事务，表结构归各模块
的 repository 所有；这里不写任何 SQL。
"""

from __future__ import annotations

from core import db
from modules.care_nav import repository as care_nav_repository
from modules.chat import repository as chat_repository
from modules.clinic_guide import repository as clinic_guide_repository
from modules.conversation import repository as conversation_repository
from modules.eye_records import repository as eye_records_repository
from modules.files import repository as files_repository
from modules.user import repository as user_repository
from modules.user import sessions
from modules.visit_prep import repository as visit_prep_repository

# 顺序即外键依赖：账号 → 登录态 → 会话/消息 → 患者记录 → 附件（引用 care_sessions）。
INITIALIZERS = (
    user_repository.init_schema,
    sessions.init_schema,
    conversation_repository.init_schema,
    chat_repository.init_schema,
    eye_records_repository.init_schema,
    visit_prep_repository.init_schema,
    eye_records_repository.init_plan_schema,
    care_nav_repository.init_schema,
    clinic_guide_repository.init_schema,
    files_repository.init_schema,
)


def init_db() -> None:
    """建表与加列。幂等，每次启动都跑一遍。"""
    db.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db.connect() as conn:
        for initialize in INITIALIZERS:
            initialize(conn)
