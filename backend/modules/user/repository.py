"""账户数据访问：`users` 表、密码哈希与账号资料。

本模块拥有 `users` 表的建表与读写，不含业务判断；登录态（`sessions` 表与 token）
在 `modules/user/sessions.py`。连接与事务来自 `core.db`。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from typing import Any, Literal

from core import db
from modules.user import sessions

# PBKDF2 迭代次数：600k 是 OWASP 2023 对 SHA256 的建议值。
# 登录一次约 0.1–0.2 秒，对交互无感，但把离线爆破成本抬高了几个数量级。
PBKDF2_ITERATIONS = 600_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    display_name  TEXT NOT NULL DEFAULT '',
    avatar        BLOB,
    created_at    REAL NOT NULL
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    """建表与加列。幂等，每次启动都跑一遍。"""
    conn.executescript(SCHEMA)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
    if "avatar" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN avatar BLOB")


# ---------------------------------------------------------------------------
# 密码
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt_hex, digest_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(expected, actual)
    except (ValueError, AttributeError):
        return False


# ---------------------------------------------------------------------------
# 账号
# ---------------------------------------------------------------------------
def create_user(username: str, password: str, display_name: str = "") -> dict[str, Any]:
    username = (username or "").strip()
    if len(username) < 3:
        raise ValueError("用户名至少 3 个字符")
    if len(password or "") < 6:
        raise ValueError("密码至少 6 位")

    user_id = db.new_id()
    with db.connect() as conn:
        try:
            conn.execute(
                "INSERT INTO users (id, username, password_hash, display_name, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (user_id, username, hash_password(password), display_name or username, db.now()),
            )
        except sqlite3.IntegrityError:
            raise ValueError("该用户名已被占用") from None
    return {"id": user_id, "username": username, "display_name": display_name or username}


def authenticate(username: str, password: str) -> tuple[dict[str, Any], str] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, username, display_name, password_hash FROM users WHERE username = ?",
            ((username or "").strip(),),
        ).fetchone()
    if not row or not verify_password(password or "", row["password_hash"]):
        return None
    user = {"id": row["id"], "username": row["username"], "display_name": row["display_name"]}
    return user, row["password_hash"]


def get_account_profile(user_id: str) -> dict[str, Any] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, username, display_name, avatar FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return dict(row) if row else None


def update_account_profile(
    user_id: str, display_name: str | None, *, update_avatar: bool, avatar: bytes | None
) -> dict[str, Any] | None:
    with db.transaction():
        with db.connect() as conn:
            conn.execute(
                "UPDATE users SET display_name = CASE WHEN ? IS NULL THEN display_name"
                " ELSE COALESCE(NULLIF(?, ''), username) END,"
                " avatar = CASE WHEN ? THEN ? ELSE avatar END WHERE id = ?",
                (display_name, display_name, update_avatar, avatar, user_id),
            )
        return get_account_profile(user_id)


def get_password_hash(user_id: str) -> str | None:
    with db.connect() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    return row["password_hash"] if row else None


def replace_password_hash(user_id: str, previous: str, replacement: str) -> bool:
    with db.connect() as conn:
        result = conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ? AND password_hash = ?",
            (replacement, user_id, previous),
        )
        return result.rowcount == 1


# ---------------------------------------------------------------------------
# 账号业务用到的语义化入口（service 不直接拼 SQL）
# ---------------------------------------------------------------------------
def register(username: str, password: str, display_name: str) -> dict[str, Any]:
    return create_user(username, password, display_name)


def login(username: str, password: str) -> dict[str, Any] | None:
    verified = authenticate(username, password)
    if not verified:
        return None
    user, password_hash = verified
    with db.transaction():
        # 验证密码后再次核对哈希，避免并发改密时旧密码签出新令牌。
        if get_password_hash(user["id"]) != password_hash:
            return None
        return {"user": user, "token": sessions.issue_token(user["id"])}


def get_profile(user_id: str) -> dict[str, Any] | None:
    return get_account_profile(user_id)


def update_profile(
    user_id: str, display_name: str | None, *, update_avatar: bool, avatar: bytes | None
) -> dict[str, Any] | None:
    return update_account_profile(
        user_id, display_name, update_avatar=update_avatar, avatar=avatar
    )


def verify_current_password(user_id: str, password: str) -> str | None:
    previous = get_password_hash(user_id)
    return previous if previous and verify_password(password, previous) else None


def change_password(
    user_id: str, token: str, previous: str, new_password: str
) -> Literal["expired", "conflict", "updated"]:
    replacement = hash_password(new_password)
    with db.transaction():
        if not sessions.is_current_token(user_id, token):
            return "expired"
        if not replace_password_hash(user_id, previous, replacement):
            return "conflict"
        sessions.revoke_other_tokens(user_id, token)
        return "updated"
