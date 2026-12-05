"""记忆库快照：按租户备份/恢复 SQLite 文件（M4）。

用法（在 ``backend/`` 下）：

    python -m scripts.memory_snapshot backup  --tenant default --out mem-default.sqlite
    python -m scripts.memory_snapshot restore --tenant default --from mem-default.sqlite

备份用 SQLite 的在线备份 API，可以在服务运行时执行；**恢复**要覆盖正在使用的库，
请先停服务（或用维护窗口），否则可能拿到旧快照。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from app.services.memory_store.library import backend_spec


def _db_path(tenant_id: str) -> Path:
    kind, config = backend_spec(tenant_id)
    if kind != "sqlite":
        raise SystemExit("快照只支持 SQLite 后端；PostgreSQL 请用 pg_dump")
    return Path(str(config["db_path"]))


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(source)) as src, sqlite3.connect(str(target)) as dst:
        src.backup(dst)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    backup = sub.add_parser("backup", help="导出某个租户的记忆库快照")
    backup.add_argument("--tenant", required=True)
    backup.add_argument("--out", required=True)

    restore = sub.add_parser("restore", help="用快照覆盖某个租户的记忆库")
    restore.add_argument("--tenant", required=True)
    restore.add_argument("--from", dest="source", required=True)

    args = parser.parse_args()
    database = _db_path(args.tenant)

    if args.command == "backup":
        if not database.exists():
            raise SystemExit(f"记忆库还不存在：{database}")
        _copy(database, Path(args.out))
        print(f"已备份 {database} -> {args.out}")
        return 0

    snapshot = Path(args.source)
    if not snapshot.exists():
        raise SystemExit(f"快照不存在：{snapshot}")
    print("警告：恢复会覆盖目标库，请确认服务已停止或处于维护窗口。")
    _copy(snapshot, database)
    print(f"已恢复 {snapshot} -> {database}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
