"""旧功能存量数据盘点与清理（默认只盘点，不删任何东西）。

改造后，患者主线不再读写这些对象：

    表：llm_configs（用户自配模型凭据）、reports、report_jobs、
        agent_traces、graph_metadata、screening_*
    目录：backend/img_store、backend/original_store、img_store/、
        original_store/、output/ 下的报告与影像产物

它们不会因为新版本上线就消失，也不该被脚本默认清掉：旧报告和原图可能仍是
需要归档或由用户导出的资料。所以这里分成"盘点"和"执行"两步：

    python tools/legacy_cleanup.py                  # 只盘点，打印数量与体积
    python tools/legacy_cleanup.py --tables         # 列出每张旧表的行数
    python tools/legacy_cleanup.py --confirm --tables     # 删除旧表
    python tools/legacy_cleanup.py --confirm --files      # 删除旧目录

执行前务必确认：
  1. 服务已停止（避免与运行中的进程抢锁）；
  2. 需要保留的旧报告与原图已经导出或备份；
  3. 数据库文件本身已备份一份。

账号、登录态、会话、消息与患者问询记录不在清理范围内。
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DB_PATH = BACKEND / "ocupanel.db"

LEGACY_TABLES = (
    "llm_configs",
    "reports",
    "report_jobs",
    "agent_traces",
    "graph_metadata",
    "screening_cases",
    "screening_versions",
    "screening_requests",
    "screening_import_previews",
    "screening_members",
    "screening_site_policy",
    "screening_sites",
)

LEGACY_DIRS = (
    BACKEND / "img_store",
    BACKEND / "original_store",
    ROOT / "img_store",
    ROOT / "original_store",
    ROOT / "output",
)

KEEP_TABLES = (
    "users", "sessions", "conversations", "messages",
    "care_sessions", "care_facts", "care_decisions", "care_cards",
    "care_materials", "care_reminders", "care_summaries",
)


def _connect() -> sqlite3.Connection | None:
    if not DB_PATH.is_file():
        return None
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def inventory_tables(conn: sqlite3.Connection, detail: bool) -> None:
    names = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    print("\n== 数据库 ==")
    print(f"文件：{DB_PATH}（{DB_PATH.stat().st_size / 1024 / 1024:.1f} MB）")
    kept = sorted(names & set(KEEP_TABLES))
    print("保留表：" + "、".join(kept) if kept else "保留表：（无）")
    found = [table for table in LEGACY_TABLES if table in names]
    if not found:
        print("旧表：没有需要清理的表")
        return
    print("旧表：")
    for table in found:
        rows = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
        print(f"  - {table}: {rows} 行")
        if detail and rows and table == "reports":
            sample = conn.execute(
                "SELECT id, created_at FROM reports ORDER BY created_at DESC LIMIT 3"
            ).fetchall()
            for row in sample:
                print(f"      最近：{row['id'][:12]}…")


def inventory_files(conn: sqlite3.Connection | None) -> None:
    print("\n== 文件 ==")
    any_found = False
    for folder in LEGACY_DIRS:
        if not folder.exists():
            continue
        any_found = True
        files = [path for path in folder.rglob("*") if path.is_file()]
        size = sum(path.stat().st_size for path in files)
        print(f"  - {folder.relative_to(ROOT)}: {len(files)} 个文件，{size / 1024 / 1024:.1f} MB")
    if not any_found:
        print("  没有需要清理的旧目录")

    print("\n== 用户自配模型凭据 ==")
    if conn is None:
        print("  没有数据库文件")
        return
    names = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "llm_configs" not in names:
        print("  llm_configs 不存在（已清理或从未使用）")
        return
    rows = conn.execute("SELECT COUNT(*) AS c FROM llm_configs").fetchone()["c"]
    print(f"  llm_configs 里还有 {rows} 条用户 API Key（已加密）。")
    print("  清理前请确认这些用户已知晓需要重新向平台申请访问，或直接删除该表。")
    print("  备份文件里的同名字段同样需要清理。")


def drop_legacy_tables(conn: sqlite3.Connection) -> None:
    names = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    for table in LEGACY_TABLES:
        if table in names:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
            print(f"  已删除表 {table}")
    conn.commit()


def remove_legacy_dirs() -> None:
    for folder in LEGACY_DIRS:
        if folder.exists():
            shutil.rmtree(folder)
            print(f"  已删除目录 {folder.relative_to(ROOT)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tables", action="store_true", help="盘点/清理数据库旧表")
    parser.add_argument("--files", action="store_true", help="盘点/清理影像与报告目录")
    parser.add_argument("--confirm", action="store_true", help="真的执行删除（默认只盘点）")
    parser.add_argument("--detail", action="store_true", help="额外打印样例行")
    args = parser.parse_args()

    conn = _connect()
    if conn is None:
        print(f"找不到数据库：{DB_PATH}")
    try:
        print("OcuPanel 旧功能存量盘点")
        print("=" * 40)
        if conn is not None:
            inventory_tables(conn, args.detail)
        inventory_files(conn)

        if not args.confirm:
            print("\n以上只是盘点。确认要删除时加 --confirm，并按需加 --tables / --files。")
            return 0

        print("\n开始执行清理")
        if conn is not None and args.tables:
            drop_legacy_tables(conn)
        if args.files:
            remove_legacy_dirs()
        if not args.tables and not args.files:
            print("  没有指定 --tables 或 --files，未删除任何内容。")
        print("完成。建议重启服务并跑一遍 tools/check_isolation.py。")
        return 0
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
