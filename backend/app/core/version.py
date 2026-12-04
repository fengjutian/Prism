"""版本信息与「有没有新版本」检查。

## 为什么不是「自更新」

容器化部署的更新方式是**拉新镜像**，不是让进程替换自己的二进制。
本仓的部署形态是 docker（`backend/Dockerfile` + `docker-compose.yml`）
与本地源码（`scripts/dev.py`），所以「自更新」在这里**不成立**——
硬做一个「下载并替换自己」的下载器，在 docker 形态下既没用又危险
（容器里换了二进制，下次重建镜像照样回到旧版）。

这里做的是它**有用**的那一半：

1. **版本信息**：现在跑的是哪个版本、哪个 commit、什么时候构建的；
2. **更新可用性检查**：有没有新版本可拉——**只读**，绝不下载、绝不替换。

「怎么升级」始终是运维的事：docker 拉新镜像，源码形态 `git pull`。
"""

from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

# API 契约版本。与 `frontend/package.json` 的 `version`、`main.py` 里
# `FastAPI(version=...)` 保持一致。
API_VERSION = "0.1.0"

# 源码形态下 git 仓库根目录：`backend/app/core/version.py` 往上四级。
_REPO_ROOT = Path(__file__).resolve().parents[3]

# 更新检查结果的缓存时间（秒）。更新检查会发外部请求，
# 不能让每次打开「关于」面板都打一次外网。
_UPDATE_CACHE_TTL_SECONDS = 3600.0

_update_cache: tuple[float, dict[str, Any]] | None = None
_git_head_cache: str | None = None
_git_head_resolved = False


# ---------------------------------------------------------------------------
# 版本信息
# ---------------------------------------------------------------------------


def _git_head() -> str | None:
    """当前源码的 git commit（拿不到就返回 None）。

    只在**源码形态**下有意义：镜像形态里没有 `.git`，靠构建期注入
    `APP_COMMIT` 更可靠。进程内缓存一次——commit 不会在运行期变。
    """
    global _git_head_cache, _git_head_resolved
    if _git_head_resolved:
        return _git_head_cache
    _git_head_resolved = True
    if not _REPO_ROOT.exists():
        return None
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # 没装 git / 超时 / 权限
        logger.debug("读 git HEAD 失败", extra={"fields": {"error": str(exc)}})
        return None
    if result.returncode != 0:
        return None
    _git_head_cache = result.stdout.strip() or None
    return _git_head_cache


def current_version() -> dict[str, Any]:
    """现在跑的这个版本的全部信息。

    版本来源的优先级：

    1. **构建期注入**（`APP_VERSION` / `APP_COMMIT` / `APP_BUILD_TIME`）——
       镜像形态走这条，值在构建时定死，运行期不可改；
    2. **git**（源码形态）：commit 取 `git rev-parse HEAD`；
    3. 都没有 → `"unknown"`。

    **取不到不是错误**：没装 git、没带 `.git`、环境变量没注入，
    都只是让 `commit` 变成 `"unknown"`，接口照常返回。
    """
    version = settings.app_version.strip()
    commit = settings.app_commit.strip()
    build_time = settings.app_build_time.strip()

    if version or commit:
        source = "env"
    else:
        source = "default"
        head = _git_head()
        if head:
            commit = head
            source = "git"

    return {
        "version": version or API_VERSION,
        "commit": commit or "unknown",
        "build_time": build_time or "unknown",
        "api_version": API_VERSION,
        "source": source,
        # 传输能力：**部署属性**，不是租户属性（见 docs/features/operations/version-and-update-check.md）。
        # 前端据此决定聊天用 WS 还是 SSE——SSE 始终是主通道，WS 只是可选。
        "ws_enabled": bool(settings.ws_enabled),
    }


# ---------------------------------------------------------------------------
# 更新可用性检查
# ---------------------------------------------------------------------------


def _version_tuple(value: str) -> tuple[int, ...] | None:
    """把 `v1.2.3` / `1.2.3+build` 解析成可比较的元组；解析不了返回 None。"""
    cleaned = value.strip().lstrip("vV").split("+")[0].strip()
    if not cleaned:
        return None
    parts: list[int] = []
    for part in cleaned.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            return None
        parts.append(int(digits))
    return tuple(parts) if parts else None


def _is_newer(latest: str, current: str) -> bool:
    """`latest` 是否比 `current` 新。

    两边都能解析成数字段时按段比较（`1.10.0 > 1.9.0`）；
    解析不了就退化成「字符串不相等即认为有更新」——
    这时宁可多提示一次，也不该把真有更新说成没有。
    """
    latest_tuple = _version_tuple(latest)
    current_tuple = _version_tuple(current)
    if latest_tuple is not None and current_tuple is not None:
        return latest_tuple > current_tuple
    return latest.strip() != current.strip()


def _fetch_latest_version(url: str) -> str:
    """从发布源读最新版本号。

    支持两种形状：GitHub Releases（`tag_name`）与通用的 `{"version": ...}`。
    """
    import httpx

    response = httpx.get(
        url,
        timeout=settings.update_check_timeout_seconds,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "open-agent-os",
        },
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        return ""
    latest = payload.get("tag_name") or payload.get("version") or payload.get("name") or ""
    return str(latest)


def check_update(force: bool = False) -> dict[str, Any]:
    """检查有没有新版本。**只读**，不做任何下载或替换。

    三种结果：

    - `checked=False, update_available=None`：**没开**或**查不到**——
      更新检查失败不该让平台报错，所以失败一律降级成「无法检查」；
    - `checked=True, update_available=True`：有更新；
    - `checked=True, update_available=False`：已是最新。

    结果按小时缓存（`force=True` 可绕过缓存）。
    """
    global _update_cache
    now = time.monotonic()
    if not force and _update_cache is not None:
        cached_at, payload = _update_cache
        if now - cached_at < _UPDATE_CACHE_TTL_SECONDS:
            return dict(payload)

    current = current_version()
    if not settings.update_check_enabled:
        return {
            "checked": False,
            "update_available": None,
            "current_version": current["version"],
            "latest_version": None,
            "message": "更新检查未启用",
        }

    url = settings.update_check_url.strip()
    if not url:
        return {
            "checked": False,
            "update_available": None,
            "current_version": current["version"],
            "latest_version": None,
            "message": "未配置更新检查地址",
        }

    try:
        latest = _fetch_latest_version(url)
    except Exception as exc:  # noqa: BLE001 - 外网不通不该让平台报错
        logger.info("更新检查失败", extra={"fields": {"error": str(exc)}})
        payload = {
            "checked": False,
            "update_available": None,
            "current_version": current["version"],
            "latest_version": None,
            "message": "无法检查更新",
        }
        _update_cache = (now, payload)
        return dict(payload)

    if not latest:
        payload = {
            "checked": False,
            "update_available": None,
            "current_version": current["version"],
            "latest_version": None,
            "message": "更新源没有返回版本号",
        }
        _update_cache = (now, payload)
        return dict(payload)

    payload = {
        "checked": True,
        "update_available": _is_newer(latest, current["version"]),
        "current_version": current["version"],
        "latest_version": latest,
        "message": "",
    }
    _update_cache = (now, payload)
    return dict(payload)


def clear_update_cache() -> None:
    """清掉更新检查的缓存（配置变了或测试用）。"""
    global _update_cache
    _update_cache = None
