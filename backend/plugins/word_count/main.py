"""word_count 插件：读一行 JSON，返回一行 JSON。

插件协议（见 docs/features/tools/plugin-protocol.md）：
- stdin 收一行 ``{"arguments": {...}}``；
- stdout 回一行 ``{"ok": true, "result": {...}}``；
- 失败回 ``{"ok": false, "error": "..."}``。

stdout 只能有这一行——日志请写 stderr。
"""

from __future__ import annotations

import json
import sys


def main() -> int:
    raw = sys.stdin.readline()
    try:
        request = json.loads(raw)
    except json.JSONDecodeError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    arguments = request.get("arguments") or {}
    text = arguments.get("text")
    if not isinstance(text, str):
        print(json.dumps({"ok": False, "error": "text 必须是字符串"}, ensure_ascii=False))
        return 0

    result = {
        "chars": len(text),
        "lines": len(text.splitlines()) if text else 0,
        "words": len(text.split()),
    }
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
