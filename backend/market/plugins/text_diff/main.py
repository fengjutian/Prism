"""text_diff：两段文本的 unified diff。

用 ``difflib`` 而不是自己按行比：行尾、空行、上下文的处理都容易写错，
而 unified diff 是模型和人都看得懂的格式。输出必须截断——diff 的大小
与输入行数成正比，一次 500 KB 的对比会直接撞上插件 64 KB 上限。
"""

from __future__ import annotations

import difflib
import json
import sys

MAX_CHARS = 20000
MAX_INPUT_CHARS = 1_000_000


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "请求不是合法 JSON"}, ensure_ascii=False))
        return 0

    arguments = envelope.get("arguments") or {}
    before = str(arguments.get("before") or "")
    after = str(arguments.get("after") or "")
    if len(before) + len(after) > MAX_INPUT_CHARS:
        print(
            json.dumps(
                {"ok": False, "error": f"两段文本合计超过 {MAX_INPUT_CHARS} 字符上限"},
                ensure_ascii=False,
            )
        )
        return 0

    try:
        context = int(arguments.get("context", 3))
    except (TypeError, ValueError):
        context = 3
    context = max(0, min(context, 10))

    label_before = str(arguments.get("label_before") or "before")[:80]
    label_after = str(arguments.get("label_after") or "after")[:80]

    lines = list(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile=label_before,
            tofile=label_after,
            lineterm="",
            n=context,
        )
    )
    diff = "\n".join(lines)
    truncated = len(diff) > MAX_CHARS
    if truncated:
        diff = diff[:MAX_CHARS] + "\n…（diff 已截断）"

    added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))

    print(
        json.dumps(
            {
                "ok": True,
                "result": {
                    "diff": diff,
                    "added": added,
                    "removed": removed,
                    "identical": not lines,
                    "truncated": truncated,
                    "lines_before": len(before.splitlines()),
                    "lines_after": len(after.splitlines()),
                },
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
