"""json_query：按点路径从 JSON 里取值。

协议见 docs/features/tools/plugin-protocol.md §3.2：
stdin 一行 {"arguments": {...}, "config": {...}}，stdout 一行 {"ok": true, "result": {...}}。
"""

from __future__ import annotations

import json
import sys


def _walk(value, parts):
    for part in parts:
        if isinstance(value, list):
            value = value[int(part)]
        elif isinstance(value, dict):
            value = value[part]
        else:
            raise KeyError(part)
    return value


def main() -> int:
    request = json.loads(sys.stdin.readline())
    arguments = request.get("arguments") or {}
    config = request.get("config") or {}

    try:
        document = json.loads(arguments.get("json") or "")
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"json 不是合法 JSON：{exc.msg}"}, ensure_ascii=False))
        return 0

    path = str(arguments.get("path") or "").strip()
    parts = [part for part in path.split(".") if part]
    try:
        found = _walk(document, parts)
    except (KeyError, IndexError, ValueError, TypeError):
        if config.get("missing_as_null", True):
            print(json.dumps({"ok": True, "result": {"path": path, "value": None}}, ensure_ascii=False))
        else:
            print(json.dumps({"ok": False, "error": f"路径不存在：{path}"}, ensure_ascii=False))
        return 0

    print(json.dumps({"ok": True, "result": {"path": path, "value": found}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
