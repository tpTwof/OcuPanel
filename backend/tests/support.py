"""测试公用支撑：临时数据库、外部服务隔离与账号夹具。

所有患者流程的回归都必须在离线环境跑：不加载向量模型、不调用真实模型、
不读写仓库里的 ocupanel.db。
"""

from __future__ import annotations

import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Iterator
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core import config, db  # noqa: E402
from database import init_db  # noqa: E402
from modules.chat.llm import LLMClient  # noqa: E402
from modules.user import repository as user_repository  # noqa: E402
from modules.user import sessions  # noqa: E402


@contextmanager
def temp_database() -> Iterator[Path]:
    """临时 SQLite：建库（含各模块表），退出时删除目录。"""
    with tempfile.TemporaryDirectory() as folder:
        db_path = Path(folder) / "ocupanel.db"
        with patch.object(db, "DB_PATH", db_path):
            init_db()
            yield db_path


@contextmanager
def offline_services() -> Iterator[None]:
    """禁用真实外部服务。需要聊天的用例在模型边界注入替身。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(config, "RAG_ENABLED", False))
        stack.enter_context(patch.object(config, "PLATFORM_LLM_API_KEY", None))
        stack.enter_context(patch.object(config, "FUNDUS_RESEARCH_ASSETS", ""))
        stack.enter_context(patch.object(config, "FUNDUS_PATIENT_RELEASE", ""))
        stack.enter_context(patch.object(config, "FUNDUS_RESEARCH_GLAUCOMA", False))
        stack.enter_context(patch.object(config, "FUNDUS_GLAUCOMA_PATIENT_RELEASE", ""))
        stack.enter_context(patch.object(LLMClient, "stream_progress", return_value=None))
        yield


def make_user(username: str = "patient-one") -> dict:
    """建一个账号并返回 (user, token) 形式的字典。"""
    user = user_repository.create_user(username, "secret123", username)
    return {"user": user, "token": sessions.issue_token(user["id"])}
