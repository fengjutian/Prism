"""记忆库维护：体检 + VACUUM（M4 存储维护）。

用法（在 ``backend/`` 下）：

    python -m scripts.memory_maintenance report --tenant default
    python -m scripts.memory_maintenance vacuum --tenant default [--backup 路径]

``vacuum`` 会先把库在线备份一份（默认 ``<db>.before-vacuum.<时间>.bak``），再执行
``VACUUM``；失败时备份仍在，不会出现「压缩一半」的库。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

from app.services.memory_store.library import backend_spec, namespace_for

_TABLES = ("raw_events", "candidates", "atoms", "episodes", "entities", "journal")


def db_path(tenant_id: str) -> Path:
    kind, config = backend_spec(tenant_id)
    if kind != "sqlite":
        raise SystemExit("维护脚本只支持 SQLite 后端；PostgreSQL 请用 pg_dump / VACUUM")
    return Path(str(config["db_path"]))


def report(path: Path, tenant_id: str, agent_id: str | None = None) -> dict[str, object]:
    """按命名空间统计各层行数与文件大小。"""
    namespace = namespace_for(tenant_id, agent_id)
    result: dict[str, object] = {
        "path": str(path),
        "bytes": path.stat().st_size if path.exists() else 0,
        "namespace": namespace,
    }
    counts: dict[str, int] = {}
    with sqlite3.connect(str(path)) as conn:
        for table in _TABLES:
            name = f"{namespace}_{table}"
            try:
                counts[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
            except sqlite3.OperationalError:
                counts[table] = 0
        result["counts"] = counts
        result["page"] = {
            "page_size": int(conn.execute("PRAGMA page_size").fetchone()[0]),
            "page_count": int(conn.execute("PRAGMA page_count").fetchone()[0]),
            "freelist": int(conn.execute("PRAGMA freelist_count").fetchone()[0]),
        }
    return result


def vacuum(path: Path) -> dict[str, object]:
    """VACUUM 前先备份；返回压缩前后的字节数。"""
    if not path.exists():
        raise SystemExit(f"记忆库不存在：{path}")
    before = path.stat().st_size
    backup = path.with_name(f"{path.name}.before-vacuum.{time.strftime('%Y%m%d-%H%M%S')}.bak")
    with sqlite3.connect(str(path)) as src, sqlite3.connect(str(backup)) as dst:
        src.backup(dst)
    with sqlite3.connect(str(path)) as conn:
        conn.execute("VACUUM")
    return {"before_bytes": before, "after_bytes": path.stat().st_size, "backup": str(backup)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("report", "vacuum"):
        command = sub.add_parser(name)
        command.add_argument("--tenant", required=True)
        command.add_argument("--agent", default=None, help="只看某个 Agent 的命名空间")
    args = parser.parse_args()

    path = db_path(args.tenant)
    if args.command == "report":
        info = report(path, args.tenant, args.agent)
        print(f"{info['path']}（{info['bytes']} 字节，命名空间 {info['namespace']}）")
        for table, count in dict(info["counts"]).items():
            print(f"  {table}: {count}")
        print(f"  freelist: {dict(info['page'])['freelist']} 页")
        return 0

    before = path.stat().st_size if path.exists() else 0
    result = vacuum(path)
    print(f"VACUUM 完成：{before} -> {result['after_bytes']} 字节；备份 {result['backup']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
