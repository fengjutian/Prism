"""prompt_guard：在最危险的几类命令执行前拦一道。

协议见 docs/features/tools/plugin-hooks.md：
stdin 一行事件 JSON，stdout 一行 ``{"ok": true, "deny": "原因"}`` 即拒绝。

这里只是**演示**：真正的强制约束应该写在策略引擎里（fail-closed），
钩子是附加检查，它自己挂了会被放行。这个插件刻意只用标准库与固定规则，
因为它默认不启用，启用了也要让人一眼看懂它在拦什么。
"""

from __future__ import annotations

import json
import sys

DANGEROUS = (
    "rm -rf /",
    "rm -rf /*",
    "mkfs",
    "dd if=",
    ":(){:|:&};:",
    "shutdown",
    "reboot",
)


def main() -> int:
    try:
        event = json.loads(sys.stdin.readline())
    except json.JSONDecodeError:
        print(json.dumps({"ok": False, "error": "事件不是合法 JSON"}, ensure_ascii=False))
        return 0

    if event.get("event") != "before_tool":
        print(json.dumps({"ok": True}, ensure_ascii=False))
        return 0

    arguments = event.get("arguments") or {}
    command = str(arguments.get("command") or "")
    hit = next((item for item in DANGEROUS if item in command), "")
    if hit:
        print(
            json.dumps(
                {"ok": True, "deny": f"命令包含高危片段 {hit!r}，已拦截"},
                ensure_ascii=False,
            )
        )
        return 0

    print(json.dumps({"ok": True}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
