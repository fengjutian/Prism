"""浏览器会话租约：一个进程内，每个 profile 至多一个 `BrowserSession`。

## 为什么要自己管租约，而不是直接用 `browser_tool()`

上游的 `browser_tool()` 内部维护一个模块级私有字典 `_registry`（按 profile 名去重），
Octop 自己也直接读它。那是**私有符号**，1.0.x 改内部结构就会断；同时它不接受
自定义 `OctopSettings`，没法把 profile / 截图目录指到我们的数据目录。

所以我们只用公共 API：`BrowserSession.create(profile=…, settings=…)`，租约表自己存，
键是宿主派生的 profile 名（见 `profiles.py`）。

## 三件事

1. **探活**：缓存里的会话可能是死的（Chrome 崩了、OOM 被杀了），复用前先做一次
   便宜的 CDP 往返（`list_tabs`），失败就丢掉重建；
2. **回收**：上游的 `idle_timeout_minutes` 默认 0（不回收），服务端不能沿用，
   否则每来一个 Agent 就多一个常驻 Chrome。回收由后台任务做，超时用
   `BROWSER_IDLE_TIMEOUT_MINUTES`；
3. **上限**：`BROWSER_MAX_SESSIONS` 满了先踢最久未用的那个。

## 单 worker 假设

租约表在进程内存里。`uvicorn --workers N` 会让每个 worker 各起一份 Chrome、
抢同一个 user-data-dir 锁；多实例部署前必须把租约挪到进程外。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.services.browser.profiles import profiles_root, screenshots_root
from app.services.browser.proxy import create_proxied

_load_octop_browser = partial(import_module, "octop_browser")
_load_profiles = partial(import_module, "octop_browser.profile")
launch_headless: ContextVar[bool | None] = ContextVar("launch_headless", default=None)
_history: deque[dict[str, Any]] = deque(maxlen=200)


def recent_sessions(tenant: str) -> list[dict[str, Any]]:
    return [row for row in _history if row["tenant"] == tenant][:50]


def profile_directory() -> Path:
    # Octop 1.0.1 uses its own default manager unless explicitly overridden.
    browser = _load_octop_browser()
    if settings.browser_profiles_dir.strip():
        return profiles_root()
    return browser.settings.profiles_dir


def frame_revision(frame: str) -> str:
    return hashlib.sha256(frame.encode("ascii")).hexdigest()


async def preview_frame(
    tenant_id: str, profile: str, *, click: tuple[str, float, float] | None = None
) -> str | None:
    """Capture an existing viewport and optionally click a matching frame."""
    lease = _LEASES.get(profile)
    if lease is None or lease.tenant_id != tenant_id:
        raise LookupError(profile)
    guard = action_guard(profile)
    if _LEASES.get(profile) is not lease:
        raise LookupError(profile)
    if guard.locked():
        return None
    async with guard:
        try:
            result = await asyncio.wait_for(
                lease.session._internal.client.send("Page.captureScreenshot", {"format": "jpeg", "quality": 65}),
                timeout=1.5,
            )
        except Exception:
            return None
        if _LEASES.get(profile) is not lease:
            raise LookupError(profile)
        frame = result.get("data")
        if click is None:
            if frame:
                lease.preview_revisions.append((frame_revision(frame), time.monotonic()))
            return frame
        revision, x, y = click
        if not frame or frame_revision(frame) != revision:
            return None
        client = lease.session._internal.client
        async with asyncio.timeout(2):
            metrics = await client.send("Page.getLayoutMetrics", {})
            viewport = metrics["cssVisualViewport"]
            if _LEASES.get(profile) is not lease:
                raise LookupError(profile)
            result = await lease.session.click(
                x=int(x * viewport["clientWidth"]), y=int(y * viewport["clientHeight"])
            )
        if result.success:
            await record_action(profile, action="browser.session.click")
            return frame
        return None


logger = logging.getLogger(__name__)

# 后台回收周期；比最短的回收阈值小就够了，具体阈值看配置。
REAP_INTERVAL_SECONDS = 30.0
# 探活给多少秒；正常 CDP 往返是毫秒级，卡住就按死会话处理。
PROBE_TIMEOUT_SECONDS = 3.0
# 关会话（含 kill Chrome）的上限，避免关一个卡死的浏览器把回收任务拖住。
CLOSE_TIMEOUT_SECONDS = 10.0


@dataclass
class Lease:
    """一个活着的会话，以及它上次被用到的时间（单调时钟）。"""

    session: Any
    profile: str
    # 归属：面板按租户过滤、按租户鉴权关闭，都靠这两个字段，
    # 不去解析 profile 字符串（名字是人给的，字段才是事实）。
    tenant_id: str
    agent_id: str | None
    # 墙钟时间：面板要显示「已运行多久」，单调时钟不能直接给人看。
    started_at: float
    last_used: float
    last_action: str | None = None
    last_url: str | None = None
    # 最近一次截图的产物（artifact_id / path），面板用它连到产物中心。
    last_screenshot: dict[str, Any] | None = None
    preview_revisions: deque[tuple[str, float]] = field(default_factory=lambda: deque(maxlen=5))
    actions: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=30))


_LEASES: dict[str, Lease] = {}
# 每个 profile 一把动作锁：同一个 Chrome 上的两次动作不能交错。
# 同一个 Agent 的两个会话（chat + cron，或者同一轮的并发工具调用）会落到同一个
# profile，不串行化的话「导航到 A」和「点击 ref_1」可能各自作用在对方的页面上。
# 锁对象不随租约删除——等在锁上的协程还持有引用，删了会放进来第二把锁。
_ACTION_LOCKS: dict[str, asyncio.Lock] = {}
_LOCK: asyncio.Lock | None = None
_LOOP: asyncio.AbstractEventLoop | None = None
_REAPER: asyncio.Task[None] | None = None


def _lock() -> asyncio.Lock:
    """取当前事件循环上的锁。

    CDP 的 WebSocket 连接绑定在创建它的事件循环上，不能跨循环复用。
    测试里每个 `asyncio.run` 都是新循环，所以循环一变就丢掉旧租约——
    真实服务只有一个循环，这段只在测试与热重载时生效。
    """
    global _LOCK, _LOOP, _REAPER
    loop = asyncio.get_running_loop()
    if _LOCK is None or _LOOP is not loop:
        if _LEASES:
            logger.info(
                "浏览器会话租约跨事件循环作废",
                extra={"fields": {"profiles": sorted(_LEASES)}},
            )
            _LEASES.clear()
            _ACTION_LOCKS.clear()
        if _REAPER is not None and not _REAPER.done():
            _REAPER.cancel()
        _REAPER = None
        _LOCK = asyncio.Lock()
        _LOOP = loop
    return _LOCK


def _require_octop_browser() -> None:
    try:
        _load_octop_browser()
    except ImportError as exc:  # pragma: no cover - 依赖缺失时装不出来
        raise RuntimeError("octop-browser 未安装，无法启动浏览器会话") from exc


def action_guard(profile: str) -> asyncio.Lock:
    """取某个 profile 的动作锁：同一个 Chrome 上的动作串行执行。

    锁在事件循环切换时随租约一起作废（`_lock()` 里清表）——旧循环上的锁拿不了。
    """
    _lock()  # 先确认循环/表已就绪（顺带完成跨循环清理）
    lock = _ACTION_LOCKS.get(profile)
    if lock is None:
        lock = asyncio.Lock()
        _ACTION_LOCKS[profile] = lock
    return lock


def _settings_for(profile: str) -> Any:
    """按我们的目录与开关构造上游设置对象。

    `idle_timeout_minutes` 显式置 0：回收由本模块做，两套计时器同时跑会互相踩。
    """
    OctopSettings = _load_octop_browser().OctopSettings

    shots = screenshots_root() / profile
    shots.mkdir(parents=True, exist_ok=True)
    profiles_root().mkdir(parents=True, exist_ok=True)
    headless = launch_headless.get()
    if headless is None:
        headless = settings.browser_headless
    return OctopSettings(
        profiles_dir=profiles_root(),
        screenshots_dir=shots,
        chrome_bin=(settings.browser_chrome_bin or None),
        idle_timeout_minutes=0.0,
        browser_mode="headless" if headless else "headed",
    )


async def _create(profile: str) -> Any:
    BrowserSession = _load_octop_browser().BrowserSession

    cfg = _settings_for(profile)
    logger.info(
        "启动浏览器会话",
        extra={"fields": {"profile": profile, "mode": cfg.browser_mode}},
    )
    manager = _load_profiles().ProfileManager(base_dir=profile_directory())
    if settings.browser_proxy_server.strip():
        return await create_proxied(BrowserSession, profile, cfg, manager, settings.browser_proxy_server.strip())
    return await BrowserSession.create(profile=profile, settings=cfg, profile_manager=manager)


async def _alive(session: Any) -> bool:
    """一次便宜的 CDP 往返：能列标签页就说明连接还活着。"""
    try:
        result = await asyncio.wait_for(session.list_tabs(), timeout=PROBE_TIMEOUT_SECONDS)
    except Exception:
        return False
    return bool(getattr(result, "success", False))


async def _close(session: Any, profile: str) -> None:
    """关连接并杀掉 Chrome；失败只记日志，不影响调用方。"""
    try:
        await asyncio.wait_for(session.close(kill=True), timeout=CLOSE_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("关闭浏览器会话失败", extra={"fields": {"profile": profile}}, exc_info=True)
    finally:
        lease = _LEASES.pop(profile, None)
        if lease is not None:
            _history.appendleft(
                {
                    "tenant": lease.tenant_id,
                    "profile": profile,
                    "agent_id": lease.agent_id,
                    "started_at": lease.started_at,
                    "ended_at": time.time(),
                    "actions": list(lease.actions),
                    "last_screenshot": lease.last_screenshot,
                }
            )


async def _evict_oldest() -> None:
    if not _LEASES:
        return
    profile, lease = min(_LEASES.items(), key=lambda item: item[1].last_used)
    logger.info(
        "浏览器会话数达到上限，回收最久未用的会话",
        extra={"fields": {"profile": profile, "limit": settings.browser_max_sessions}},
    )
    await _close(lease.session, profile)


async def get_session(
    profile: str,
    *,
    tenant_id: str | None = None,
    agent_id: str | None = None,
) -> Any:
    """取得（必要时启动）某个 profile 的会话。

    调用方只传宿主派生的 profile 名，不传用户输入。
    """
    _require_octop_browser()
    async with _lock():
        lease = _LEASES.get(profile)
        if lease is not None:
            if await _alive(lease.session):
                lease.last_used = time.monotonic()
                return lease.session
            logger.warning(
                "浏览器会话已失活，重建",
                extra={"fields": {"profile": profile}},
            )
            await _close(lease.session, profile)

        if len(_LEASES) >= max(1, int(settings.browser_max_sessions)):
            await _evict_oldest()

        session = await _create(profile)
        now = time.monotonic()
        _LEASES[profile] = Lease(
            session=session,
            profile=profile,
            tenant_id=str(tenant_id or ""),
            agent_id=agent_id,
            started_at=time.time(),
            last_used=now,
        )
        _ensure_reaper()
        return session


async def record_action(
    profile: str,
    *,
    action: str,
    url: str | None = None,
    screenshot: dict[str, Any] | None = None,
) -> None:
    """记下会话最近做了什么（面板展示用）。会话不在就静默忽略。"""
    async with _lock():
        lease = _LEASES.get(profile)
        if lease is None:
            return
        lease.last_used = time.monotonic()
        lease.last_action = action
        if not action.startswith("browser.session."):
            lease.preview_revisions.clear()
        if screenshot is None or not lease.actions or lease.actions[-1]["action"] != action:
            lease.actions.append({"at": time.time(), "action": action})
        if url:
            lease.last_url = url
        if screenshot is not None:
            lease.last_screenshot = screenshot


def snapshot(tenant_id: str) -> list[dict[str, Any]]:
    """列出某租户当前的会话快照（按最近使用排序）。

    只返回进程内活着的会话：这是**运维视角**，不是历史记录。
    """
    now_mono = time.monotonic()
    now_wall = time.time()
    rows: list[dict[str, Any]] = []
    for lease in _LEASES.values():
        if lease.tenant_id != str(tenant_id):
            continue
        rows.append(
            {
                "profile": lease.profile,
                "agent_id": lease.agent_id,
                "started_at": lease.started_at,
                "uptime_seconds": max(0, int(now_wall - lease.started_at)),
                "idle_seconds": max(0, int(now_mono - lease.last_used)),
                "last_action": lease.last_action,
                "last_url": lease.last_url,
                "last_screenshot": lease.last_screenshot,
            }
        )
    rows.sort(key=lambda row: row["idle_seconds"])
    return rows


def owns(tenant_id: str, profile: str) -> bool:
    """这个 profile 是否属于该租户（关闭会话前的鉴权）。"""
    lease = _LEASES.get(profile)
    return lease is not None and lease.tenant_id == str(tenant_id)


async def reap_idle(*, now: float | None = None) -> list[str]:
    """回收空闲超时的会话，返回被关掉的 profile 名。

    `now` 只给测试用：传一个「未来」的单调时钟就能立刻触发回收，
    不需要真的等十分钟。
    """
    timeout = float(settings.browser_idle_timeout_minutes) * 60.0
    if timeout <= 0:
        return []
    moment = time.monotonic() if now is None else now
    closed: list[str] = []
    async with _lock():
        for profile, lease in list(_LEASES.items()):
            if moment - lease.last_used >= timeout:
                logger.info(
                    "回收空闲浏览器会话",
                    extra={"fields": {"profile": profile, "idle_seconds": round(moment - lease.last_used)}},
                )
                await _close(lease.session, profile)
                closed.append(profile)
    return closed


async def _reaper_loop() -> None:
    while True:
        await asyncio.sleep(REAP_INTERVAL_SECONDS)
        try:
            await reap_idle()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("浏览器会话回收失败")


def _ensure_reaper() -> None:
    global _REAPER
    if _REAPER is not None and not _REAPER.done():
        return
    _REAPER = asyncio.create_task(_reaper_loop())


async def close_all() -> None:
    """关掉所有会话与回收任务；服务端停机和测试收尾用。"""
    global _REAPER
    if _REAPER is not None and not _REAPER.done():
        _REAPER.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await _REAPER
    _REAPER = None
    async with _lock():
        for profile, lease in list(_LEASES.items()):
            await _close(lease.session, profile)


async def close_session(profile: str) -> bool:
    """按 profile 关掉一个会话（策略违规、显式断开时用）。

    返回是否真的关了一个会话；没有租约时返回 `False`，调用方不必区分。
    """
    async with _lock():
        lease = _LEASES.get(profile)
        if lease is None:
            return False
        await _close(lease.session, profile)
        return True


def lease_profiles() -> list[str]:
    """当前持有租约的 profile（只读快照，给测试与诊断用）。"""
    return sorted(_LEASES)


# The remote clipboard is never accessed. Only explicitly selected plain text is returned.
_SELECTION = """(() => {
  const el = document.activeElement;
  if (el?.type === "password") return "";
  const text = typeof el?.selectionStart === "number"
    ? el.value.slice(el.selectionStart, el.selectionEnd)
    : window.getSelection()?.toString();
  return (text || "").slice(0, 16384);
})()"""
_KEY_CODES = {
    "Enter": 13,
    "Backspace": 8,
    "Delete": 46,
    "Tab": 9,
    "Escape": 27,
    "Home": 36,
    "End": 35,
    "ArrowLeft": 37,
    "ArrowUp": 38,
    "ArrowRight": 39,
    "ArrowDown": 40,
    "PageUp": 33,
    "PageDown": 34,
}


async def preview_input(tenant: str, profile: str, revision: str, kind: str, data: dict[str, Any]) -> str | None:
    lease = _LEASES.get(profile)
    if lease is None or lease.tenant_id != tenant:
        raise LookupError(profile)
    # Typing and blinking carets change pixels between keystrokes. Bind a burst
    # to recently delivered frames of this lease, invalidated by agent actions.
    async with asyncio.timeout(3), action_guard(profile):
        if _LEASES.get(profile) is not lease:
            raise LookupError(profile)
        if not any(r == revision and time.monotonic() - at < 4 for r, at in lease.preview_revisions):
            return None
        client = lease.session._internal.client
        selected = ""
        if kind == "text":
            await client.send("Input.insertText", {"text": data["text"]})
        elif kind == "wheel":
            metrics = await client.send("Page.getLayoutMetrics", {})
            view = metrics["cssVisualViewport"]
            await client.send(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseWheel",
                    "x": data["x"] * view["clientWidth"],
                    "y": data["y"] * view["clientHeight"],
                    "deltaX": data["dx"],
                    "deltaY": data["dy"],
                },
            )
        elif kind == "copy":
            result = await client.send("Runtime.evaluate", {"expression": _SELECTION, "returnByValue": True})
            selected = result["result"]["value"]
        elif kind == "key":
            key = data["key"]
            select_all = key == "SelectAll"
            params = {
                "key": "a" if select_all else key,
                "code": "KeyA" if select_all else key,
                "windowsVirtualKeyCode": 65 if select_all else _KEY_CODES[key],
                "modifiers": 2 if select_all else (8 if data["shift"] else 0),
            }
            down = {"type": "rawKeyDown", **params}
            if select_all:
                down["commands"] = ["selectAll"]
            if key == "Enter":
                down.update(type="keyDown", text="\r")
            await client.send("Input.dispatchKeyEvent", down)
            await client.send("Input.dispatchKeyEvent", {"type": "keyUp", **params})
        await record_action(profile, action=f"browser.session.{kind}")
        return selected
