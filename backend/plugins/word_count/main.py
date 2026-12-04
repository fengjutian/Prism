"""word_count 插件：读一行 JSON，返回一行 JSON。

插件协议（见 docs/features/tools/plugin-protocol.md）：

- stdin 收一行 ``{"arguments": {...}, "config": {...}}``；
- stdout 回一行 ``{"ok": true, "result": {...}}``；
- 失败回 ``{"ok": false, "error": "..."}``。

``arguments`` 是模型给的调用参数；``config`` 是人在界面上填的**每 Agent 配置**
（清单里的 ``config_fields`` 声明了它有哪些字段）。两者不要混用：
模型能改前者，改不了后者。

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
    config = request.get("config") or {}
    text = arguments.get("text")
    if not isinstance(text, str):
        print(json.dumps({"ok": False, "error": "text 必须是字符串"}, ensure_ascii=False))
        return 0

    count_cjk = bool(config.get("count_cjk_as_words", False))
    words = len(text.split())
    if count_cjk:
        # 中文没有空格分隔：按「每段连续的 CJK 算一个词」粗略估算。
        cjk = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
        words += cjk

    result = {
        "chars": len(text),
        "lines": len(text.splitlines()) if text else 0,
        "words": words,
    }
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
