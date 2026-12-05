"""regex_extract：按正则抽片段，结果形状对齐前端 table 渲染器。"""

from __future__ import annotations

import json
import re
import sys


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    config = request.get("config") or {}

    text = str(arguments.get("text") or "")
    pattern = str(arguments.get("pattern") or "")
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        print(json.dumps({"ok": False, "error": f"正则有误：{exc}"}, ensure_ascii=False))
        return 0

    limit = int(config.get("max_matches") or 20)
    rows = []
    for match in regex.finditer(text):
        rows.append([match.group(0), *[group or "" for group in match.groups()]])
        if len(rows) >= limit:
            break

    columns = ["match"] + [f"group{i}" for i in range(1, (regex.groups or 0) + 1)]
    print(
        json.dumps(
            {"ok": True, "result": {"columns": columns, "rows": rows, "total": len(rows)}},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
