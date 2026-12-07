"""csv_sql：CSV → 内存 SQLite → 一条只读 SELECT。

三个关键取舍：

1. **类型推断而不是全 TEXT**：全 TEXT 时 `WHERE sales > 20` 按字符串比较，
   `"12" > "9"` 为假，模型会得到静默错误的结果。整列可解析才转 INTEGER/REAL。
2. **query_only 而不是关键字黑名单**：`PRAGMA query_only=ON` 由 SQLite 自己
   拒绝写操作，绕过 `WITH ... DELETE` 这类黑名单挡不住的写法。
3. **单条语句**：`sqlite3.execute` 本来就不接受多条，不额外做分号切分
   （切分反而会把字符串字面量里的分号切坏）。
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import sys

MAX_INPUT_CHARS = 1_000_000
MAX_ROWS_LIMIT = 1000
DEFAULT_MAX_ROWS = 200
MAX_ERROR_CHARS = 300
# 进度回调每 10000 个 opcode 一次；超过这个次数就中断，防笛卡尔积拖死进程。
MAX_PROGRESS_STEPS = 20_000


class Invalid(Exception):
    """输入不合法。"""


def _unique_columns(raw: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    columns: list[str] = []
    for index, item in enumerate(raw):
        base = (item or "").strip() or f"col{index + 1}"
        count = seen.get(base, 0) + 1
        seen[base] = count
        columns.append(base if count == 1 else f"{base}_{count}")
    return columns


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _column_type(values: list[str]) -> str:
    ints = 0
    floats = 0
    seen = 0
    for value in values:
        text = (value or "").strip()
        if not text:
            continue
        seen += 1
        try:
            int(text)
            ints += 1
            continue
        except ValueError:
            pass
        try:
            float(text)
            floats += 1
        except ValueError:
            return "TEXT"
    if seen == 0:
        return "TEXT"
    if ints == seen:
        return "INTEGER"
    if ints + floats == seen:
        return "REAL"
    return "TEXT"


def _convert(value: str, kind: str) -> object:
    text = (value or "").strip()
    if not text:
        return None
    if kind == "INTEGER":
        return int(text)
    if kind == "REAL":
        return float(text)
    return value


def _load(rows: list[list[str]], columns: list[str]) -> sqlite3.Connection:
    """按列推断类型建表。行会被补齐到列数（CSV 允许短行）。"""
    normalised: list[list[str]] = []
    for row in rows:
        padded = list(row[: len(columns)]) + [""] * max(0, len(columns) - len(row))
        normalised.append(padded)

    types = [
        _column_type([row[index] for row in normalised])
        for index in range(len(columns))
    ]

    connection = sqlite3.connect(":memory:")
    definition = ", ".join(
        f"{_quote(name)} {kind}" for name, kind in zip(columns, types, strict=True)
    )
    connection.execute(f"CREATE TABLE data ({definition})")
    placeholders = ", ".join("?" for _ in columns)
    connection.executemany(
        f"INSERT INTO data VALUES ({placeholders})",
        [
            [_convert(row[index], types[index]) for index in range(len(columns))]
            for row in normalised
        ],
    )
    connection.commit()
    return connection


def _run_query(connection: sqlite3.Connection, query: str, max_rows: int) -> dict:
    connection.execute("PRAGMA query_only = ON")
    steps = [0]

    def _progress() -> bool:
        steps[0] += 1
        return steps[0] > MAX_PROGRESS_STEPS

    connection.set_progress_handler(_progress, 10000)

    cursor = connection.execute(query)
    fetch = cursor.fetchmany(max_rows + 1)
    truncated = len(fetch) > max_rows
    rows = fetch[:max_rows]
    columns = [item[0] for item in (cursor.description or [])]
    return {
        "columns": columns,
        "rows": [list(row) for row in rows],
        "row_count": len(rows),
        "truncated": truncated,
    }


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    arguments = envelope.get("arguments") or {}
    config = envelope.get("config") or {}

    try:
        text = str(arguments.get("csv") or "")
        if not text.strip():
            raise Invalid("csv 不能为空")
        if len(text) > MAX_INPUT_CHARS:
            raise Invalid(f"csv 超过 {MAX_INPUT_CHARS} 字符上限")

        query = str(arguments.get("query") or "").strip()
        if not query:
            raise Invalid("query 不能为空")

        try:
            max_rows = int(config.get("max_rows") or DEFAULT_MAX_ROWS)
        except (TypeError, ValueError):
            max_rows = DEFAULT_MAX_ROWS
        max_rows = max(1, min(max_rows, MAX_ROWS_LIMIT))

        reader = csv.reader(io.StringIO(text))
        records = [row for row in reader if row]
        if not records:
            raise Invalid("csv 里没有数据行")

        has_header = bool(arguments.get("has_header", True))
        if has_header:
            columns = _unique_columns(records[0])
            body = records[1:]
        else:
            width = max(len(row) for row in records)
            columns = [f"col{index + 1}" for index in range(width)]
            body = records

        connection = _load(body, columns)
        try:
            result = _run_query(connection, query, max_rows)
        finally:
            connection.close()
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
        return 0
    except Invalid as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 0
    except csv.Error as exc:
        print(json.dumps({"ok": False, "error": f"CSV 解析失败：{exc}"}, ensure_ascii=False))
        return 0
    except sqlite3.Error as exc:
        print(
            json.dumps(
                {"ok": False, "error": f"SQL 执行失败：{str(exc)[:MAX_ERROR_CHARS]}"},
                ensure_ascii=False,
            )
        )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
