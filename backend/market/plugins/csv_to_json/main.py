"""csv_to_json：CSV → 表格形状（columns + rows）。"""

from __future__ import annotations

import csv
import io
import json
import sys


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    config = request.get("config") or {}

    text = str(arguments.get("csv") or "")
    if not text.strip():
        print(json.dumps({"ok": False, "error": "csv 不能为空"}, ensure_ascii=False))
        return 0

    limit = int(config.get("max_rows") or 100)
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        print(json.dumps({"ok": True, "result": {"columns": [], "rows": []}}, ensure_ascii=False))
        return 0

    has_header = bool(arguments.get("has_header", True))
    columns = rows[0] if has_header else [f"col{i + 1}" for i in range(len(rows[0]))]
    body = rows[1:] if has_header else rows
    truncated = len(body) > limit
    print(
        json.dumps(
            {
                "ok": True,
                "result": {
                    "columns": columns,
                    "rows": body[:limit],
                    "truncated": truncated,
                    "total_rows": len(body),
                },
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
