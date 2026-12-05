"""uuid_gen：批量生成 UUID v4。"""

from __future__ import annotations

import json
import sys
import uuid


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    config = request.get("config") or {}

    try:
        count = int(arguments.get("count") or 5)
    except (TypeError, ValueError):
        print(json.dumps({"ok": False, "error": "count 必须是整数"}, ensure_ascii=False))
        return 0
    if not 1 <= count <= 100:
        print(json.dumps({"ok": False, "error": "count 必须在 1 到 100 之间"}, ensure_ascii=False))
        return 0

    hyphenated = bool(config.get("hyphenated", True))
    values = [str(uuid.uuid4()) if hyphenated else uuid.uuid4().hex for _ in range(count)]
    print(
        json.dumps(
            {"ok": True, "result": {"columns": ["uuid"], "rows": [[value] for value in values]}},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
