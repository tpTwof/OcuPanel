"""Create and verify a consistent OcuPanel SQLite backup, including committed WAL data."""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


def backup_database(source: Path, destination: Path) -> None:
    source = source.resolve(strict=True)
    destination = destination.resolve()
    # Opening first with exclusive creation protects an existing backup or source database.
    with destination.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as original, closing(
            sqlite3.connect(destination)
        ) as backup:
            original.backup(backup)
            if backup.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("备份未通过 SQLite 完整性检查")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="当前使用的 OcuPanel 数据库")
    parser.add_argument("destination", type=Path, help="有访问控制且尚不存在的备份文件路径")
    args = parser.parse_args()
    try:
        backup_database(args.source, args.destination)
    except (OSError, sqlite3.Error) as error:
        parser.exit(1, f"备份失败（{type(error).__name__}）\n")
    print("数据库备份已通过 SQLite 完整性检查。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
