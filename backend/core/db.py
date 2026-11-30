"""SQLite 连接与事务基元。

这里只放"怎么连、怎么提交"这类与业务无关的能力：路径、连接、事务、时钟与 ID。
表结构与 SQL 归各模块的 `repository`，建库编排在 `backend/database.py`。

设计取舍：
- **只用标准库 sqlite3**，不引 ORM。表少、查询形态固定，写 SQL 比引 SQLAlchemy 划算。
- **每个请求开一条连接**（`connect()` 上下文管理器）。SQLite 的连接不能跨线程，
  而 FastAPI 用线程池跑同步代码；用连接池反而要处理线程亲和性，得不偿失。
"""

from __future__ import annotations

import secrets
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

DB_PATH = Path(__file__).resolve().parents[1] / "ocupanel.db"
_transaction_connection: ContextVar[sqlite3.Connection | None] = ContextVar(
    "transaction_connection", default=None,
)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """一个请求一条连接。WAL 让读不阻塞写，适合"边写记录边查历史"。"""
    existing = _transaction_connection.get()
    if existing is not None:
        yield existing
        return
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        # 级联删除（ON DELETE CASCADE 带自引用 reply_to）需要临时文件做 deferred-FK
        # 记账；在 TMP/TEMP 不可写的环境（CI 沙箱、只读容器）会触发
        # SQLITE_CANTOPEN，把临时对象放到内存里即可规避，且不影响任何语义。
        conn.execute("PRAGMA temp_store=MEMORY")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def transaction(*, write: bool = True) -> Iterator[sqlite3.Connection]:
    """同步业务的一次原子读写；内部 repository 调用共用连接。

    不可跨线程传递连接，也不可在此事务内调用模型或网络服务。
    """
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        token = _transaction_connection.set(conn)
        try:
            yield conn
        finally:
            _transaction_connection.reset(token)


def new_id() -> str:
    return secrets.token_hex(16)


def now() -> float:
    return time.time()
