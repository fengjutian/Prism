"""Inspect small offline SQLite copies. No client SQL, database URI or filesystem connection."""

from __future__ import annotations

import math
import sqlite3
import time
from contextlib import closing
from pathlib import PurePath
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services.tooling.workspace import sqlite_reports
from app.services.tooling.workspace.local_directory import read_local_bytes

TOOLS = {
    **{k: v[0] for k, v in sqlite_reports.SQL.items()},
    "database.storage": "查看 SQLite 数据库页大小、总页数和可复用的空闲整页空间。",
    "database.quick_check": "快速检查 SQLite 副本完整性，只返回是否通过，不检查外键一致性。",
    "database.count": "统计 SQLite 普通表的总行数，不返回记录内容。",
    "database.foreign_keys": "查看 SQLite 表的外键列、引用目标和更新删除规则。",
    "database.tables": "列出授权目录内 SQLite 独立副本中的普通表，最多 200 项。",
    "database.schema": "查看指定 SQLite 表的列名、类型、主键和非空约束。",
    "database.indexes": "查看指定 SQLite 表的索引、唯一性和索引列。",
    "database.query": "只读查询授权 SQLite 副本。必须指定列，where 仅支持等值条件，最多 100 行。",
    "database.explain": "查看结构化 SQLite 查询的执行计划，不返回数据行。",
}
_FIELD = {"type": "string", "minLength": 1, "maxLength": 128}


def schema(name: str) -> dict:
    if name in sqlite_reports.SQL:
        return sqlite_reports.schema(name)
    props: dict[str, Any] = {"path": {"type": "string", "minLength": 1, "maxLength": 1024}}
    if name not in {"database.tables", "database.storage", "database.quick_check"}:
        props["table"] = _FIELD
    if name in {"database.query", "database.explain"}:
        props["columns"] = {"type": "array", "items": _FIELD, "minItems": 1, "maxItems": 16, "uniqueItems": True}
        props["where"] = {
            "type": "object",
            "maxProperties": 8,
            "propertyNames": _FIELD,
            "additionalProperties": {"type": ["string", "number", "null", "boolean"], "maxLength": 1024},
        }
        props["limit"] = {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}
    return {
        "type": "object",
        "properties": props,
        "required": [k for k in props if k not in {"where", "limit"}],
        "additionalProperties": False,
    }


def register(db: Session) -> None:
    existing = set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(TOOLS))))
    for name, description in TOOLS.items():
        if name not in existing:
            db.add(
                ToolDefinition(
                    name=name,
                    description=description,
                    input_schema=schema(name),
                    execution_type="builtin",
                    enabled=True,
                    read_only=True,
                    timeout_seconds=10,
                )
            )
    db.flush()


def _invalid() -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        "请使用授权目录内有效的非 WAL 模式 SQLite 副本，并检查表名和列名。",
        status_code=422,
    )


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"blob_bytes": len(value)}
    if isinstance(value, str) and len(value) > 256:
        return value[:256] + "…"
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _inspect(conn: sqlite3.Connection, name: str, args: dict) -> dict:
    if name in sqlite_reports.SQL:
        return sqlite_reports.report(conn, name, args, _quote, _value)
    if name == "database.quick_check":
        return {"ok": conn.execute("PRAGMA main.quick_check(1)").fetchone() == ("ok",)}
    if name == "database.storage":
        size = conn.execute("PRAGMA main.page_size").fetchone()[0]
        pages = conn.execute("PRAGMA main.page_count").fetchone()[0]
        free = conn.execute("PRAGMA main.freelist_count").fetchone()[0]
        return {
            "page_size": size,
            "page_count": pages,
            "free_pages": free,
            "total_bytes": pages * size,
            "free_bytes": free * size,
        }
    tables = [
        row[1]
        for row in conn.execute("PRAGMA main.table_list")
        if row[2] == "table" and not row[1].lower().startswith("sqlite_")
    ]
    if name == "database.tables":
        return {"tables": sorted(tables)[:200], "truncated": len(tables) > 200}
    table = args["table"]
    if table not in tables:
        raise _invalid()
    if name == "database.count":
        return {"count": conn.execute(f"SELECT count(*) FROM main.{_quote(table)}").fetchone()[0]}
    if name == "database.foreign_keys":
        rows = conn.execute(f"PRAGMA main.foreign_key_list({_quote(table)})").fetchmany(101)
        keys = ("id", "seq", "target_table", "column", "target_column", "on_update", "on_delete", "match")
        return {
            "foreign_keys": [dict(zip(keys, row, strict=True)) for row in rows[:100]],
            "truncated": len(rows) > 100,
        }
    if name == "database.indexes":
        indexes: list[dict[str, Any]] = []
        for row in conn.execute(f"PRAGMA main.index_list({_quote(table)})"):
            if len(indexes) == 100:
                return {"indexes": indexes, "truncated": True}
            index_columns = conn.execute(f"PRAGMA main.index_info({_quote(row[1])})").fetchmany(32)
            indexes.append({"name": row[1], "unique": bool(row[2]), "columns": [f[2] for f in index_columns]})
        return {"indexes": indexes, "truncated": False}
    info = conn.execute(f"PRAGMA main.table_info({_quote(table)})").fetchall()
    if name == "database.schema":
        return {
            "columns": [{"name": r[1], "type": r[2], "not_null": bool(r[3]), "primary_key": r[5]} for r in info]
        }
    fields = {r[1] for r in info}
    columns = args["columns"]
    where = args.get("where", {})
    limit = args.get("limit", 20)
    if not columns or not set(columns).union(where) <= fields or not 1 <= limit <= 100:
        raise _invalid()
    sql = f"SELECT {', '.join(map(_quote, columns))} FROM main.{_quote(table)}"
    if where:
        sql += " WHERE " + " AND ".join(f"{_quote(key)} IS ?" for key in where)
    sql += " LIMIT ?"
    values = (*where.values(), limit + 1)
    if name == "database.explain":
        return {"plan": [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, values)]}
    if name != "database.query":
        raise _invalid()
    result_rows: list[list[Any]] = []
    for row in conn.execute(sql, values):
        if len(result_rows) == limit:
            return {"columns": columns, "rows": result_rows, "truncated": True}
        result_rows.append([_value(v) for v in row])
    return {"columns": columns, "rows": result_rows, "truncated": False}


def inspect(name: str, args: dict, grant: str) -> dict:
    path = args["path"]
    if PurePath(path).suffix.lower() not in {".sqlite", ".sqlite3", ".db"}:
        raise _invalid()
    data = read_local_bytes(path, grant_key=grant)
    if not data.startswith(b"SQLite format 3\x00") or data[18:20] != b"\x01\x01":
        raise _invalid()
    if not hasattr(sqlite3.Connection, "deserialize"):
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "当前 SQLite 组件不支持内存快照。", status_code=503)
    try:
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.deserialize(data)
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA query_only=ON")
            conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
            deadline = time.monotonic() + 2
            conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            return _inspect(conn, name, args)
    except (sqlite3.Error, ValueError, OverflowError) as exc:
        raise _invalid() from exc
