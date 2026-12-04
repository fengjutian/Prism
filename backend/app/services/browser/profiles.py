"""浏览器 profile：登录态的名字与目录。

## 为什么 profile 名必须由宿主派生

Chrome 的 user-data-dir 里躺着 cookie、localStorage 和已登录会话——**它就是凭据**。
上游只把 profile 当成一个字符串名字（`BrowserSession.create(profile="work")`），
不会校验这个 `work` 属于谁；Octop 是在宿主层用 `user-<id>` 硬编码保证隔离的。

所以这里做两件事：

1. **名字由宿主算**：`t-<租户>-a-<Agent>`，模型只能给 URL，给不了 profile；
2. **目录按 profile 分**：`profiles_root()/<profile>`，绝不复用全局 `~/.octop-browser`
   （那是上游 CLI 的单机默认路径，没有租户概念）。
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.config import settings

# 会进文件名的字符：只留保守集合，其余一律压成下划线（含 `/`、`..`）。
_PROFILE_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")
_MAX_PART = 32


def browser_enabled() -> bool:
    """运维是否打开了浏览器工具（默认关闭）。"""
    return bool(settings.browser_enabled)


def _safe(part: str, fallback: str) -> str:
    cleaned = _PROFILE_UNSAFE.sub("_", part).strip("._")
    if not cleaned:
        return fallback
    return cleaned[:_MAX_PART]


def profile_name(*, tenant_id: str | None, agent_id: str | None) -> str:
    """把「租户 + Agent」压成一个可做目录名的 profile 名。

    同一个 Agent 的多次调用共用一个 profile（登录态要跨轮次保留）；
    不同 Agent / 不同租户**必须**不同名，否则 A 的 cookie 会被 B 读到。
    """
    tenant = _safe(str(tenant_id or "default"), "default")
    agent = _safe(str(agent_id or "shared"), "shared")
    return f"t-{tenant}-a-{agent}"


def profiles_root() -> Path:
    """profile 根目录：`BROWSER_PROFILES_DIR`，留空落 ARTIFACT_DIR 下。"""
    raw = (settings.browser_profiles_dir or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path(settings.artifact_dir).expanduser() / "browser" / "profiles").resolve()


def screenshots_root() -> Path:
    """截图目录：与 profiles 平级，避免 Chrome 把 PNG 写进 user-data-dir。"""
    return profiles_root().parent / "screenshots"


def allowed_hosts() -> tuple[str, ...]:
    """`BROWSER_ALLOWED_HOSTS` 解析结果；空元组表示不限制。"""
    raw = (settings.browser_allowed_hosts or "").strip()
    if not raw:
        return ()
    return tuple(item.strip().lower().rstrip(".") for item in raw.split(",") if item.strip())
