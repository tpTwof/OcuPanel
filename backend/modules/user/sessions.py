"""登录态：`sessions` 表、token 签发与校验。

token 方案刻意做得简单：随机串存 SQLite，带过期时间，不用 JWT。理由是没有必要
为单实例小应用引入签名密钥轮换、时钟偏移这一套；JWT 的好处（无状态、跨服务）
在这里一条都用不上，反而多一个「注销不掉」的坑。
"""

from __future__ import annotations

import secrets
import sqlite3
from datetime import timedelta

from core import db
from modules.user.models import User

# token 有效期：7 天。演示/内部使用足够，过期后重新登录即可。
TOKEN_TTL = timedelta(days=7)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_user ON sessions(user_id);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def issue_token(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    ts = db.now()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, user_id, ts, ts + TOKEN_TTL.total_seconds()),
        )
    return token


def revoke_token(token: str) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def revoke_other_tokens(user_id: str, current_token: str) -> None:
    with db.connect() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND token <> ?", (user_id, current_token))


def is_current_token(user_id: str, token: str) -> bool:
    user = user_from_token(token)
    return bool(user and user["id"] == user_id)


def user_from_token(token: str) -> User | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT s.user_id, s.expires_at, u.username, u.display_name"
            " FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
            (token,),
        ).fetchone()
        if not row:
            return None
        if row["expires_at"] < db.now():
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            return None
    return {
        "id": row["user_id"],
        "username": row["username"],
        "display_name": row["display_name"],
    }


def purge_expired() -> int:
    """清掉过期登录态。启动时跑一次，返回删除条数。"""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'"
        ).fetchone()
        if row is None:
            return 0
        cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (db.now(),))
        return cur.rowcount or 0
