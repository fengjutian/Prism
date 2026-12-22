"""记忆库维护：体检 + VACUUM（SQLite / PostgreSQL）。

用法（在 ``backend/`` 下）：

    python -m scripts.memory_maintenance report --tenant default
    python -m scripts.memory_maintenance vacuum --tenant default

SQLite 的 ``vacuum`` 会先把库在线备份一份（``<db>.before-vacuum.<时间>.bak``）再执行；
PostgreSQL 的 ``VACUUM (ANALYZE)`` 不破坏数据，且必须在 autocommit 下运行，不做备份。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any

from app.services.memory_store.library import backend_spec, namespace_for

_load_psycopg = partial(import_module, "psycopg")
_load_session = partial(import_module, "app.db.session")
_load_library = partial(import_module, "app.services.memory_store.library")


_TABLES = ("raw_events", "candidates", "atoms", "episodes", "entities", "journal")


def backend_name(tenant_id: str) -> str:
    kind, _config = backend_spec(tenant_id)
    return kind


def db_path(tenant_id: str) -> Path:
    kind, config = backend_spec(tenant_id)
    if kind != "sqlite":
        raise SystemExit("这个租户用的是 PostgreSQL；请用 pg_report / pg_vacuum")
    return Path(str(config["db_path"]))


def report(path: Path, tenant_id: str, agent_id: str | None = None) -> dict[str, Any]:
    """SQLite：按命名空间统计各层行数与文件大小。"""
    namespace = namespace_for(tenant_id, agent_id)
    result: dict[str, Any] = {
        "backend": "sqlite",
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


def vacuum(path: Path) -> dict[str, Any]:
    """SQLite：先备份再 VACUUM；返回压缩前后的字节数。"""
    if not path.exists():
        raise SystemExit(f"记忆库不存在：{path}")
    before = path.stat().st_size
    backup = path.with_name(f"{path.name}.before-vacuum.{time.strftime('%Y%m%d-%H%M%S')}.bak")
    with sqlite3.connect(str(path)) as src, sqlite3.connect(str(backup)) as dst:
        src.backup(dst)
    with sqlite3.connect(str(path)) as conn:
        conn.execute("VACUUM")
    return {"before_bytes": before, "after_bytes": path.stat().st_size, "backup": str(backup)}


# ---------------------------------------------------------------------------
# PostgreSQL：共享 schema + namespace 列，表名不带前缀
# ---------------------------------------------------------------------------


def _pg_connect(tenant_id: str) -> tuple[Any, str]:
    psycopg = _load_psycopg()

    _kind, config = backend_spec(tenant_id)
    conn = psycopg.connect(str(config["dsn"]), autocommit=True)
    row = conn.execute(
        "SELECT table_schema FROM information_schema.tables WHERE table_name = 'memory_nodes' LIMIT 1"
    ).fetchone()
    if row is None:
        conn.close()
        raise SystemExit("找不到 memory_nodes：确认 DATABASE_URL 指向记忆库所在数据库")
    return conn, str(row[0])


def pg_report(tenant_id: str, agent_id: str | None = None) -> dict[str, Any]:
    namespace = namespace_for(tenant_id, agent_id)
    conn, schema = _pg_connect(tenant_id)
    try:
        counts: dict[str, int] = {}
        for table in _TABLES:
            counts[table] = int(
                conn.execute(
                    f'SELECT COUNT(*) FROM "{schema}"."{table}" WHERE namespace = %s', (namespace,)
                ).fetchone()[0]
            )
        size = int(conn.execute("SELECT pg_database_size(current_database())").fetchone()[0])
    finally:
        conn.close()
    return {
        "backend": "postgres",
        "schema": schema,
        "bytes": size,
        "namespace": namespace,
        "counts": counts,
    }


def pg_vacuum(tenant_id: str) -> dict[str, Any]:
    """普通 VACUUM：回收空间但不阻塞读写；VACUUM FULL 需要排他锁，不在这里做。"""
    conn, schema = _pg_connect(tenant_id)
    try:
        before = int(conn.execute("SELECT pg_database_size(current_database())").fetchone()[0])
        conn.execute(f'VACUUM (ANALYZE) "{schema}"."{_TABLES[0]}"')
        after = int(conn.execute("SELECT pg_database_size(current_database())").fetchone()[0])
    finally:
        conn.close()
    return {"before_bytes": before, "after_bytes": after, "backup": ""}


def consolidate(tenant_id: str, agent_id: str | None = None, *, dry_run: bool = True) -> dict[str, Any]:
    """去重压缩（上游 consolidate 的高相似规则判定，不调用模型）。"""
    SessionLocal = _load_session().SessionLocal
    LibraryStore = _load_library().LibraryStore

    with SessionLocal() as db:
        return LibraryStore(db, tenant_id).consolidate(agent_id=agent_id, dry_run=dry_run)


def backfill_vectors(tenant_id: str, agent_id: str | None = None) -> int:
    """把已有记忆原子写入向量索引；未开启 MEMORY_VECTOR_ENABLED 时返回 0。"""
    SessionLocal = _load_session().SessionLocal
    LibraryStore = _load_library().LibraryStore

    with SessionLocal() as db:
        return LibraryStore(db, tenant_id).backfill_vectors(agent_id=agent_id)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("report", "vacuum"):
        command = sub.add_parser(name)
        command.add_argument("--tenant", required=True)
        command.add_argument("--agent", default=None, help="只看某个 Agent 的命名空间")
    command = sub.add_parser("consolidate", help="合并同实体内的高相似重复记忆")
    command.add_argument("--tenant", required=True)
    command.add_argument("--agent", default=None, help="只看某个 Agent 的命名空间")
    command.add_argument("--apply", action="store_true", help="真正写入（默认 dry-run）")
    command = sub.add_parser("backfill-vectors", help="把已有原子写入向量索引")
    command.add_argument("--tenant", required=True)
    command.add_argument("--agent", default=None, help="只看某个 Agent 的命名空间")
    args = parser.parse_args()

    if args.command == "backfill-vectors":
        count = backfill_vectors(args.tenant, args.agent)
        print(f"backfill-vectors: {count}")
        return 0

    if args.command == "consolidate":
        result = consolidate(args.tenant, args.agent, dry_run=not args.apply)
        mode = "dry-run" if result["dry_run"] else "applied"
        print(f"consolidate ({mode}):")
        for key in (
            "entities_scanned",
            "duplicate_clusters_found",
            "atoms_deprecated",
            "llm_calls",
            "journal_rows_added",
        ):
            print(f"  {key}: {result[key]}")
        return 0

    kind = backend_name(args.tenant)
    if kind == "postgres":
        info = pg_report(args.tenant, args.agent) if args.command == "report" else pg_vacuum(args.tenant)
        print(f"postgres schema={info.get('schema', '')} namespace={info.get('namespace', '')}")
        for table, count in dict(info.get("counts") or {}).items():
            print(f"  {table}: {count}")
        print(f"  bytes: {info['before_bytes'] if 'before_bytes' in info else info['bytes']}")
        return 0

    path = db_path(args.tenant)
    if args.command == "report":
        info = report(path, args.tenant, args.agent)
        print(f"{info['path']}（{info['bytes']} 字节，命名空间 {info['namespace']}）")
        for table, count in dict(info["counts"]).items():
            print(f"  {table}: {count}")
        print(f"  freelist: {dict(info['page'])['freelist']} 页")
        return 0

    result = vacuum(path)
    print(f"VACUUM 完成：{result['before_bytes']} -> {result['after_bytes']} 字节；备份 {result['backup']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
