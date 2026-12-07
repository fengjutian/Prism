"""path_guard：在文件工具调用前拦下敏感路径。

**这是附加检查，不是强制边界**：钩子失败会被放行（见 plugin_hooks.py），
真正的强制约束应该写在策略引擎里。它的价值是「模型手滑读 .env」这种
高频小事不用改策略，启用一次就覆盖所有 local_directory.* 调用。

只检查 ``path`` / ``pattern`` 两个参数：文件工具只认这两个入口，别的参数
（比如 edit 的 old/new）不是路径，查了只会误伤正文输。
"""

from __future__ import annotations

import json
import re
import sys

# 目录名：整段命中就拒绝（`.git/config`、`.ssh/id_rsa`）。
SENSITIVE_DIRS = {".git", ".ssh", ".aws", ".gnupg", ".kube", ".docker"}
# 文件名：精确命中或前缀（.env.local）就拒绝。
SENSITIVE_NAMES = {".env", ".npmrc", ".pypirc", ".netrc", "credentials", "id_rsa", "id_ed25519"}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore")

ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|//|/)")


def _blocked(path: str) -> str:
    normalised = path.replace("\\", "/")
    if ABSOLUTE.match(path):
        return "只接受相对路径"
    parts = [part for part in normalised.split("/") if part and part != "."]
    if ".." in parts:
        return "路径里不能有 .."
    for part in parts:
        if part.lower() in SENSITIVE_DIRS:
            return f"目录 {part} 属于敏感区域"
    name = parts[-1].lower() if parts else ""
    if name in SENSITIVE_NAMES or name.startswith(".env."):
        return f"文件 {name} 可能含凭据"
    if name.endswith(SENSITIVE_SUFFIXES):
        return f"文件 {name} 是密钥/证书"
    return ""


def main() -> int:
    try:
        event = json.loads(sys.stdin.readline())
    except ValueError:
        print(json.dumps({"ok": False, "error": "事件不是合法 JSON"}, ensure_ascii=False))
        return 0

    if event.get("event") != "before_tool":
        print(json.dumps({"ok": True}, ensure_ascii=False))
        return 0

    tool = str(event.get("tool") or "")
    if not tool.startswith("local_directory."):
        print(json.dumps({"ok": True}, ensure_ascii=False))
        return 0

    arguments = event.get("arguments") or {}
    for key in ("path", "pattern"):
        value = arguments.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        reason = _blocked(value.strip())
        if reason:
            print(
                json.dumps(
                    {"ok": True, "deny": f"{tool} 的 {key}={value!r}：{reason}"},
                    ensure_ascii=False,
                )
            )
            return 0

    print(json.dumps({"ok": True}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
