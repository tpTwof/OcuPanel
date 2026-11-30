"""就医导航的数据访问与建表。

只在本模块的表上建表/迁移；院区事实为运营维护内容，本模块只提供读取与纠错受理。
初始数据为可核实的演示院区，供契约联调；运营建档后台不在此契约范围内。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from core import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS care_nav_campuses (
    campus_id        TEXT PRIMARY KEY,
    hospital_name    TEXT NOT NULL,
    campus_name      TEXT NOT NULL,
    city             TEXT NOT NULL,
    aliases          TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'active',
    maintainer_label TEXT NOT NULL DEFAULT '',
    review_due_at    TEXT NOT NULL DEFAULT '',
    data_updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS care_nav_campus_city ON care_nav_campuses(city, campus_name);

CREATE TABLE IF NOT EXISTS care_nav_fields (
    campus_id         TEXT NOT NULL REFERENCES care_nav_campuses(campus_id) ON DELETE CASCADE,
    field_key         TEXT NOT NULL,
    label             TEXT NOT NULL,
    value             TEXT,
    source_label      TEXT NOT NULL,
    verified_at       TEXT NOT NULL,
    valid_until       TEXT,
    verification_state TEXT NOT NULL,
    pending_text      TEXT,
    sort_order        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (campus_id, field_key)
);

CREATE TABLE IF NOT EXISTS care_nav_links (
    id                TEXT PRIMARY KEY,
    campus_id         TEXT NOT NULL REFERENCES care_nav_campuses(campus_id) ON DELETE CASCADE,
    label             TEXT NOT NULL,
    link_kind         TEXT NOT NULL,
    target_org        TEXT NOT NULL,
    url               TEXT NOT NULL,
    applies_to        TEXT NOT NULL,
    verified_at       TEXT NOT NULL,
    valid_until       TEXT,
    verification_state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS care_nav_link_campus ON care_nav_links(campus_id);

CREATE TABLE IF NOT EXISTS care_nav_phones (
    id                TEXT PRIMARY KEY,
    campus_id         TEXT NOT NULL REFERENCES care_nav_campuses(campus_id) ON DELETE CASCADE,
    label             TEXT NOT NULL,
    phone_kind        TEXT NOT NULL,
    number            TEXT,
    source_label      TEXT NOT NULL,
    verification_state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS care_nav_phone_campus ON care_nav_phones(campus_id);

CREATE TABLE IF NOT EXISTS care_nav_accessibility (
    id                TEXT PRIMARY KEY,
    campus_id         TEXT NOT NULL REFERENCES care_nav_campuses(campus_id) ON DELETE CASCADE,
    label             TEXT NOT NULL,
    detail            TEXT,
    source_label      TEXT NOT NULL,
    verification_state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS care_nav_access_campus ON care_nav_accessibility(campus_id);

CREATE TABLE IF NOT EXISTS care_nav_corrections (
    correction_id  TEXT PRIMARY KEY,
    campus_id      TEXT NOT NULL REFERENCES care_nav_campuses(campus_id) ON DELETE CASCADE,
    field_key      TEXT NOT NULL,
    suggested_text TEXT NOT NULL,
    source_url     TEXT,
    state          TEXT NOT NULL DEFAULT 'submitted',
    accepted_at    REAL NOT NULL,
    review_due_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS care_nav_correction_campus ON care_nav_corrections(campus_id, accepted_at);
"""


def _ts(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # 演示院区：只 INSERT OR IGNORE，不覆盖运营后台后续维护的值。
    updated = _ts("2026-11-28T09:00:00+08:00")
    conn.executemany(
        "INSERT OR IGNORE INTO care_nav_campuses"
        " (campus_id, hospital_name, campus_name, city, aliases, status, maintainer_label, review_due_at, data_updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("nav-hz-001", "杭州市第一人民医院", "杭州市第一人民医院城北院区", "杭州",
             "市一医院,城北", "active", "城北院区服务台", "2026-12-20", updated),
            ("nav-hz-002", "杭州市第一人民医院", "杭州市第一人民医院城西院区", "杭州",
             "市一医院,城西", "active", "城西院区服务台", "2026-12-20", updated),
            ("nav-nb-001", "宁波市第一医院", "宁波市第一医院眼科院区", "宁波",
             "宁一医院", "active", "眼科院区服务台", "2026-12-18", updated),
        ],
    )
    conn.executemany(
        "INSERT OR IGNORE INTO care_nav_fields"
        " (campus_id, field_key, label, value, source_label, verified_at, valid_until,"
        "  verification_state, pending_text, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("nav-hz-001", "address", "院区地址", "杭州市拱墅区建国北路 88 号",
             "医院官网院区介绍", "2026-11-20", None, "verified", None, 1),
            ("nav-hz-001", "clinic_floor", "眼科门诊位置", None,
             "医院官微公告", "2026-09-01", "2026-11-01", "expired",
             "楼层信息待院区确认，请以医院总机核实", 2),
            ("nav-hz-002", "address", "院区地址", "杭州市西湖区文三路 210 号",
             "医院官网院区介绍", "2026-11-20", None, "verified", None, 1),
            ("nav-nb-001", "address", "院区地址", None,
             "医院官网公告", "2026-10-10", None, "pending_review",
             "院区地址待院区确认", 1),
        ],
    )
    conn.executemany(
        "INSERT OR IGNORE INTO care_nav_links"
        " (id, campus_id, label, link_kind, target_org, url, applies_to, verified_at, valid_until, verification_state)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("link-hz-001", "nav-hz-001", "官方预约入口", "booking",
             "杭州市第一人民医院官网", "https://www.hz-hospital.example.cn/booking/chengbei",
             "杭州市第一人民医院城北院区", "2026-11-20", None, "verified"),
            ("link-nb-001", "nav-nb-001", "官方联系方式", "contact",
             "宁波市第一医院官网", "https://www.nb-hospital.example.cn/contact",
             "宁波市第一医院眼科院区", "2026-10-10", None, "verified"),
        ],
    )
    conn.executemany(
        "INSERT OR IGNORE INTO care_nav_phones"
        " (id, campus_id, label, phone_kind, number, source_label, verification_state)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("phone-hz-001", "nav-hz-001", "医院总机", "general", "0571-8600 1234",
             "医院官网联系我们", "verified"),
            ("phone-nb-001", "nav-nb-001", "医院总机", "general", None,
             "医院官网公告", "pending_review"),
        ],
    )
    conn.execute(
        "INSERT OR IGNORE INTO care_nav_accessibility"
        " (id, campus_id, label, detail, source_label, verification_state) VALUES (?, ?, ?, ?, ?, ?)",
        ("access-hz-001", "nav-hz-001", "门诊楼无障碍入口", "院区南门电梯直达 3 层",
         "院区服务台公告", "verified"),
    )


def list_cities() -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT c.city, COUNT(DISTINCT c.hospital_name) AS hospital_count"
            " FROM care_nav_campuses c WHERE c.status = 'active' GROUP BY c.city ORDER BY c.city"
        ).fetchall()


def data_version() -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute("SELECT MAX(data_updated_at) AS updated_at FROM care_nav_campuses").fetchone()


def search_campuses(city: str, q: str | None, limit: int, offset: int) -> tuple[list[sqlite3.Row], int]:
    where = ["c.status = 'active'", "c.city = ?"]
    args: list[object] = [city]
    if q:
        where.append("(c.hospital_name LIKE ? OR c.campus_name LIKE ? OR c.aliases LIKE ?)")
        args += [f"%{q}%"] * 3
    clause = " AND ".join(where)
    with db.connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS n FROM care_nav_campuses c WHERE {clause}", args
        ).fetchone()["n"]
        rows = conn.execute(
            f"SELECT c.campus_id, c.hospital_name, c.campus_name, c.city, f.value AS address,"
            f" f.verification_state FROM care_nav_campuses c"
            f" LEFT JOIN care_nav_fields f ON f.campus_id = c.campus_id AND f.field_key = 'address'"
            f" WHERE {clause} ORDER BY c.campus_name, c.campus_id LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()
    return rows, total


def get_campus(campus_id: str) -> sqlite3.Row | None:
    with db.connect() as conn:
        return conn.execute("SELECT * FROM care_nav_campuses WHERE campus_id = ?", (campus_id,)).fetchone()


def list_fields(campus_id: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT field_key, label, value, source_label, verified_at, valid_until,"
            " verification_state, pending_text FROM care_nav_fields"
            " WHERE campus_id = ? ORDER BY sort_order, field_key", (campus_id,),
        ).fetchall()


def list_links(campus_id: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT label, link_kind, target_org, url, applies_to, verified_at, valid_until,"
            " verification_state FROM care_nav_links WHERE campus_id = ? ORDER BY id", (campus_id,),
        ).fetchall()


def list_phones(campus_id: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT label, phone_kind, number, source_label, verification_state"
            " FROM care_nav_phones WHERE campus_id = ? ORDER BY id", (campus_id,),
        ).fetchall()


def list_accessibility(campus_id: str) -> list[sqlite3.Row]:
    with db.connect() as conn:
        return conn.execute(
            "SELECT label, detail, source_label, verification_state"
            " FROM care_nav_accessibility WHERE campus_id = ? ORDER BY id", (campus_id,),
        ).fetchall()


def field_keys(campus_id: str) -> set[str]:
    with db.connect() as conn:
        return {
            row["field_key"] for row in conn.execute(
                "SELECT field_key FROM care_nav_fields WHERE campus_id = ?", (campus_id,)
            )
        }


def insert_correction(
    correction_id: str, campus_id: str, field_key: str, suggested_text: str,
    source_url: str | None, accepted_at: float, review_due_at: str,
) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO care_nav_corrections"
            " (correction_id, campus_id, field_key, suggested_text, source_url, state, accepted_at, review_due_at)"
            " VALUES (?, ?, ?, ?, ?, 'submitted', ?, ?)",
            (correction_id, campus_id, field_key, suggested_text, source_url, accepted_at, review_due_at),
        )


def pending_corrections() -> list[sqlite3.Row]:
    """维护人受理队列（非本契约端点）；这里只返回待核实内容。"""
    with db.connect() as conn:
        return conn.execute(
            "SELECT * FROM care_nav_corrections WHERE state = 'submitted' ORDER BY accepted_at"
        ).fetchall()
