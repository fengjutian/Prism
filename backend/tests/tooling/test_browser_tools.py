"""`browser.*` 工具：规格、注册、隔离与执行分派。

这里**不**启动 Chrome：真正的浏览器行为放在 `test_real_browser_smoke`，
需要 `BROWSER_E2E=1` 和本机 Chrome，默认跳过。理由是没有浏览器的 CI 上
「拉起 Chromium」既慢又不稳定，而这些用例要守住的是宿主接线，不是 CDP。
"""

from __future__ import annotations

import asyncio
import functools
import http.server
import json
import os
import threading
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.browser import sessions as browser_sessions
from app.services.browser.profiles import allowed_hosts, profile_name, profiles_root
from app.services.browser.tools import (
    BROWSER_BACK_TOOL,
    BROWSER_CLICK_TOOL,
    BROWSER_DOM_TOOL,
    BROWSER_EVAL_TOOL,
    BROWSER_FILL_TOOL,
    BROWSER_HOVER_TOOL,
    BROWSER_NAVIGATE_TOOL,
    BROWSER_RELOAD_TOOL,
    BROWSER_SCREENSHOT_TOOL,
    BROWSER_SCROLL_TOOL,
    BROWSER_SELECT_TOOL,
    BROWSER_TOOL_NAMES,
    BROWSER_TOOLS,
    BROWSER_TOOLS_DEFAULT,
    BROWSER_TYPE_TOOL,
    BROWSER_WAIT_TOOL,
    CONDITIONAL_TOOL_NAMES,
    DOM_LEVELS,
    WRITE_TOOL_NAMES,
    _host_allowed,
    _tab_url_allowed,
    ensure_browser_tools,
    run_browser_tool,
)
from app.services.governance.policy import PolicyEngine
from app.services.tooling.core import executor as tool_executor
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS
from app.services.tooling.core.registry import assert_valid_schema


def _tool_def(name: str, *, timeout: float = 5.0) -> ToolDefinition:
    return ToolDefinition(
        name=name,
        execution_type="builtin",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        enabled=True,
        read_only=True,
        timeout_seconds=timeout,
    )


# ---------------------------------------------------------------------------
# 规格
# ---------------------------------------------------------------------------


def test_specs_declare_valid_json_schema():
    for tool in BROWSER_TOOLS:
        assert_valid_schema(tool.schema)
        assert tool.schema.get("additionalProperties") is False
        # 只读与否由 WRITE_TOOL_NAMES 决定，这里只保证它是个明确的布尔值
        assert isinstance(tool.read_only, bool)


def test_specs_have_no_profile_parameter():
    """profile 必须由宿主派生——模型能传 profile 就能读别人的登录态。"""
    for tool in BROWSER_TOOLS:
        properties = tool.schema.get("properties", {})
        assert "profile" not in properties


def test_navigate_requires_url():
    navigate = next(tool for tool in BROWSER_TOOLS if tool.name == BROWSER_NAVIGATE_TOOL)
    assert navigate.schema["required"] == ["url"]


def test_dom_levels_match_upstream():
    assert set(DOM_LEVELS) == {"minimal", "interactive", "full", "structured"}


def test_browser_tools_are_not_default_allowed():
    """进了默认放行名单就等于绕过策略，这条是防回退的闸。"""
    assert set(BROWSER_TOOL_NAMES) & set(DEFAULT_ALLOWED_TOOLS) == set()


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------


def test_registration_is_off_by_default(client):
    with SessionLocal() as db:
        assert ensure_browser_tools(db) == []
        assert db.scalar(select(ToolDefinition).where(ToolDefinition.name == BROWSER_NAVIGATE_TOOL)) is None


def test_registration_when_enabled_is_idempotent(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)

    with SessionLocal() as db:
        created = ensure_browser_tools(db)
        db.commit()
        assert set(created) == set(BROWSER_TOOL_NAMES)

        rows = {
            row.name: row
            for row in db.scalars(select(ToolDefinition).where(ToolDefinition.name.in_(BROWSER_TOOL_NAMES)))
        }
        assert set(rows) == set(BROWSER_TOOL_NAMES)
        assert all(row.execution_type == "builtin" for row in rows.values())
        assert all(row.enabled for row in rows.values())
        # 写操作必须落成 read_only=False，否则 Ask / Plan 模式下会露出可写动作
        assert {name for name, row in rows.items() if not row.read_only} == set(WRITE_TOOL_NAMES)

        # 第二次播种不该重复插入
        assert ensure_browser_tools(db) == []


# ---------------------------------------------------------------------------
# profile 隔离
# ---------------------------------------------------------------------------


def test_profile_names_isolate_tenant_and_agent():
    base = profile_name(tenant_id="tenant-a", agent_id="agent-1")
    assert base != profile_name(tenant_id="tenant-b", agent_id="agent-1")
    assert base != profile_name(tenant_id="tenant-a", agent_id="agent-2")
    assert base == profile_name(tenant_id="tenant-a", agent_id="agent-1")


def test_profile_name_cannot_escape_profiles_root():
    name = profile_name(tenant_id="../../etc", agent_id="a/b")
    assert "/" not in name
    assert "\\" not in name
    assert ".." not in name
    # 落进 profiles 根目录的正下方，而不是它的父目录
    assert (profiles_root() / name).parent == profiles_root()


def test_allowed_hosts_is_empty_by_default(monkeypatch):
    monkeypatch.setattr(settings, "browser_allowed_hosts", "")
    assert allowed_hosts() == ()


def test_allowed_hosts_matches_subdomains_only(monkeypatch):
    monkeypatch.setattr(settings, "browser_allowed_hosts", "example.com, corp.test")
    hosts = allowed_hosts()
    assert _host_allowed("example.com", hosts)
    assert _host_allowed("www.example.com", hosts)
    assert not _host_allowed("example.com.evil.test", hosts)
    assert not _host_allowed("evilexample.com", hosts)


# ---------------------------------------------------------------------------
# 策略：注册了也不等于能用
# ---------------------------------------------------------------------------


def test_policy_denies_browser_tool_without_rule(client):
    with SessionLocal() as db:
        decision = PolicyEngine(db).evaluate_tool(agent_id=None, tool=_tool_def(BROWSER_NAVIGATE_TOOL))
    assert decision.allowed is False
    assert "默认拒绝" in decision.reason


def test_policy_allows_browser_tool_only_with_explicit_rule(client, monkeypatch):
    from app.models.entities import PolicyRule

    monkeypatch.setattr(settings, "browser_enabled", True)
    with SessionLocal() as db:
        db.add(PolicyRule(agent_id=None, tool_name=BROWSER_NAVIGATE_TOOL, effect="allow", priority=100))
        db.commit()
        decision = PolicyEngine(db).evaluate_tool(agent_id=None, tool=_tool_def(BROWSER_NAVIGATE_TOOL))
    assert decision.allowed is True


# ---------------------------------------------------------------------------
# 参数闸（这些在拉起 Chrome 之前就要拒掉）
# ---------------------------------------------------------------------------


def test_tools_refuse_to_run_when_disabled(monkeypatch):
    """开关关掉后，库里残留的工具行也不能执行。"""
    monkeypatch.setattr(settings, "browser_enabled", False)
    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_NAVIGATE_TOOL, {"url": "https://example.com"}))
    assert exc.value.status_code == 403
    assert "BROWSER_ENABLED" in exc.value.message


def test_navigate_rejects_non_http_scheme(monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_NAVIGATE_TOOL, {"url": "file:///etc/passwd"}))
    assert exc.value.status_code == 422


def test_navigate_rejects_missing_url(monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_NAVIGATE_TOOL, {}))
    assert exc.value.status_code == 422


def test_navigate_rejects_backslash_host_override(monkeypatch):
    """`https://evil\\@allowed.example/`：urlsplit 认为主机是 allowed，Chrome 去 evil。"""
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "allowed.example")

    with pytest.raises(AppError) as exc:
        asyncio.run(
            run_browser_tool(
                BROWSER_NAVIGATE_TOOL,
                {"url": "https://evil.example\\@allowed.example/"},
            )
        )
    assert exc.value.status_code == 422
    assert "反斜杠" in exc.value.message

    # 跳转后的复查同样不能把这种 URL 当成白名单主机。
    assert not _tab_url_allowed("https://evil.example\\@allowed.example/", ("allowed.example",))


def test_navigate_rejects_host_outside_allowlist(monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "example.com")
    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_NAVIGATE_TOOL, {"url": "https://evil.test/login"}))
    assert exc.value.status_code == 403


def test_dom_tree_rejects_unknown_level(monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_DOM_TOOL, {"level": "everything"}))
    assert exc.value.status_code == 422


# ---------------------------------------------------------------------------
# 执行器：异步内建的分派与超时
# ---------------------------------------------------------------------------


def test_executor_dispatches_async_builtin(monkeypatch):
    seen: dict[str, object] = {}

    async def fake(tool_name, arguments, **kwargs):
        seen["tool"] = tool_name
        seen["kwargs"] = kwargs
        return {"echo": arguments.get("text")}

    monkeypatch.setitem(tool_executor.BUILTIN_ASYNC_IMPLEMENTATIONS, "test.async", fake)
    result = asyncio.run(tool_executor.execute_tool(_tool_def("test.async"), {"text": "hi"}, agent_id="agent-1"))

    assert result == {"echo": "hi"}
    assert seen["tool"] == "test.async"
    assert seen["kwargs"]["agent_id"] == "agent-1"  # type: ignore[index]


def test_executor_times_out_async_builtin(monkeypatch):
    async def slow(tool_name, arguments, **kwargs):
        await asyncio.sleep(1.0)
        return {}

    monkeypatch.setitem(tool_executor.BUILTIN_ASYNC_IMPLEMENTATIONS, "test.slow", slow)
    with pytest.raises(AppError) as exc:
        asyncio.run(tool_executor.execute_tool(_tool_def("test.slow", timeout=0.01), {}))
    assert exc.value.status_code == 504


def test_unknown_async_name_still_fails_loudly():
    with pytest.raises(AppError) as exc:
        asyncio.run(tool_executor.execute_tool(_tool_def("browser.nope"), {}))
    assert exc.value.status_code == 500


# ---------------------------------------------------------------------------
# 会话租约：回收与上限（不启真实浏览器）
# ---------------------------------------------------------------------------


class _FakeSession:
    def __init__(self) -> None:
        self.closed = False
        self.close_kill = False

    async def list_tabs(self):
        return SimpleNamespace(success=True, content=[], error=None)

    async def close(self, *, kill: bool = False):
        self.closed = True
        self.close_kill = kill


def test_idle_lease_is_reaped_without_touching_chrome(monkeypatch):
    fake = _FakeSession()

    async def fake_create(profile):
        return fake

    monkeypatch.setattr(browser_sessions, "_create", fake_create)
    monkeypatch.setattr(settings, "browser_idle_timeout_minutes", 10.0)

    async def scenario():
        await browser_sessions.close_all()
        session = await browser_sessions.get_session("t-a-a-b")
        assert session is fake
        assert browser_sessions.lease_profiles() == ["t-a-a-b"]

        # 立刻回收：还没到阈值
        assert await browser_sessions.reap_idle() == []

        # 把一个「未来」的单调时钟喂进去，等价于真的过了 11 分钟
        closed = await browser_sessions.reap_idle(now=time.monotonic() + 11 * 60)
        assert closed == ["t-a-a-b"]
        assert fake.closed is True
        assert fake.close_kill is True
        assert browser_sessions.lease_profiles() == []
        await browser_sessions.close_all()

    asyncio.run(scenario())


def test_lease_is_reused_while_alive(monkeypatch):
    created: list[str] = []

    async def fake_create(profile):
        created.append(profile)
        return _FakeSession()

    monkeypatch.setattr(browser_sessions, "_create", fake_create)

    async def scenario():
        await browser_sessions.close_all()
        first = await browser_sessions.get_session("t-a-a-b")
        second = await browser_sessions.get_session("t-a-a-b")
        assert first is second
        assert created == ["t-a-a-b"]
        await browser_sessions.close_all()

    asyncio.run(scenario())


def test_session_cap_evicts_oldest(monkeypatch):
    async def fake_create(profile):
        return _FakeSession()

    monkeypatch.setattr(browser_sessions, "_create", fake_create)
    monkeypatch.setattr(settings, "browser_max_sessions", 1)

    async def scenario():
        await browser_sessions.close_all()
        await browser_sessions.get_session("t-a-a-one")
        await browser_sessions.get_session("t-a-a-two")
        # 上限 1：先来的被踢掉，只留后一个
        assert browser_sessions.lease_profiles() == ["t-a-a-two"]
        await browser_sessions.close_all()

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# P1：写操作标记、参数前置校验、跳转守卫
# ---------------------------------------------------------------------------


def test_write_tools_are_not_read_only():
    by_name = {tool.name: tool for tool in BROWSER_TOOLS}
    for name in WRITE_TOOL_NAMES:
        assert by_name[name].read_only is False, name
    # 无副作用的动作仍是只读：Ask / Plan 模式下要能看到它们
    for name in (BROWSER_SCROLL_TOOL, BROWSER_HOVER_TOOL, BROWSER_WAIT_TOOL):
        assert by_name[name].read_only is True, name


def test_write_tools_require_ref():
    by_name = {tool.name: tool for tool in BROWSER_TOOLS}
    # press 按的是键，不需要 ref；其余写操作都按 ref 定位元素。
    for name in (BROWSER_CLICK_TOOL, BROWSER_FILL_TOOL, BROWSER_TYPE_TOOL, BROWSER_SELECT_TOOL):
        assert "ref" in by_name[name].schema["required"], name


def test_wait_schema_requires_a_condition():
    wait = next(tool for tool in BROWSER_TOOLS if tool.name == BROWSER_WAIT_TOOL)
    assert wait.schema["anyOf"] == [
        {"required": ["url_contains"]},
        {"required": ["text"]},
        {"required": ["selector"]},
    ]


def test_bad_arguments_do_not_launch_browser(monkeypatch):
    """参数不合法时不该拉起 Chrome——校验必须在 get_session 之前。"""
    monkeypatch.setattr(settings, "browser_enabled", True)

    async def boom(profile):
        raise AssertionError("参数不合法时不应该启动浏览器")

    monkeypatch.setattr(browser_sessions, "get_session", boom)

    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_CLICK_TOOL, {}))
    assert exc.value.status_code == 422


def test_wait_without_condition_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_WAIT_TOOL, {}))
    assert exc.value.status_code == 422


def test_tab_url_allowed_rules():
    hosts = ("example.com",)
    assert _tab_url_allowed("https://www.example.com/x", hosts)
    # 空白页与浏览器内部页不是「到达了某个站点」
    assert _tab_url_allowed("about:blank", hosts)
    assert _tab_url_allowed("chrome://newtab/", hosts)
    assert not _tab_url_allowed("file:///etc/passwd", hosts)
    assert not _tab_url_allowed("https://evil.test/", hosts)


class _GuardedSession:
    """点击之后「页面已经跳到别处」的假会话。"""

    def __init__(self, urls: list[str]) -> None:
        self.urls = urls

    async def click(self, *, ref: str):
        return SimpleNamespace(success=True, content=f"clicked {ref}", error=None, metadata=None, metrics=None)

    async def list_tabs(self):
        tabs = [
            {"tab_id": str(index), "url": url, "title": "", "active": index == 0}
            for index, url in enumerate(self.urls)
        ]
        return SimpleNamespace(success=True, content="", error=None, metadata={"tabs": tabs})


def _patch_guard_session(monkeypatch, session, closed: list[str]) -> None:
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "example.com")

    async def fake_get(profile, **kwargs):
        return session

    async def fake_close(profile):
        closed.append(profile)
        return True

    monkeypatch.setattr(browser_sessions, "get_session", fake_get)
    monkeypatch.setattr(browser_sessions, "close_session", fake_close)


def test_click_that_lands_off_allowlist_closes_session(monkeypatch):
    closed: list[str] = []
    _patch_guard_session(monkeypatch, _GuardedSession(["https://evil.test/steal"]), closed)

    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_CLICK_TOOL, {"ref": "btn_1"}, agent_id="agent-1"))

    assert exc.value.status_code == 403
    assert closed  # 越界即关会话，而不是「只报错，会话还活着」


def test_click_within_allowlist_keeps_session(monkeypatch):
    closed: list[str] = []
    _patch_guard_session(monkeypatch, _GuardedSession(["https://www.example.com/ok"]), closed)

    result = asyncio.run(run_browser_tool(BROWSER_CLICK_TOOL, {"ref": "btn_1"}, agent_id="agent-1"))

    assert result["success"] is True
    assert closed == []


def test_http_hosts_are_unrestricted_without_allowlist(monkeypatch):
    """开发模式（白名单为空）不该因为访问 localhost 被拦。"""
    closed: list[str] = []
    _patch_guard_session(monkeypatch, _GuardedSession(["http://127.0.0.1:8080/"]), closed)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "")

    result = asyncio.run(run_browser_tool(BROWSER_CLICK_TOOL, {"ref": "btn_1"}, agent_id="agent-1"))

    assert result["success"] is True
    assert closed == []


def test_local_file_redirect_is_blocked_without_host_allowlist(monkeypatch):
    closed: list[str] = []
    _patch_guard_session(monkeypatch, _GuardedSession(["file:///workspace/private.html"]), closed)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "")

    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_CLICK_TOOL, {"ref": "btn_1"}, agent_id="agent-1"))

    assert exc.value.status_code == 403
    assert closed


# ---------------------------------------------------------------------------
# 历史导航 + eval_js（双开关）
# ---------------------------------------------------------------------------


def test_history_tools_are_read_only_and_on_by_default():
    by_name = {tool.name: tool for tool in BROWSER_TOOLS}
    for name in (BROWSER_BACK_TOOL, BROWSER_RELOAD_TOOL):
        assert by_name[name].read_only is True
        assert by_name[name].schema["additionalProperties"] is False

    default_names = {tool.name for tool in BROWSER_TOOLS_DEFAULT}
    assert {BROWSER_BACK_TOOL, BROWSER_RELOAD_TOOL} <= default_names
    # eval_js 不在默认集合里：它要第二个开关
    assert CONDITIONAL_TOOL_NAMES == (BROWSER_EVAL_TOOL,)
    assert BROWSER_EVAL_TOOL not in default_names


def test_eval_js_is_not_registered_without_its_own_flag(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_eval_js_enabled", False)

    with SessionLocal() as db:
        created = ensure_browser_tools(db)
        db.commit()
        assert BROWSER_EVAL_TOOL not in created
        assert db.scalar(select(ToolDefinition).where(ToolDefinition.name == BROWSER_EVAL_TOOL)) is None


def test_eval_js_registration_requires_approval(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_eval_js_enabled", True)

    with SessionLocal() as db:
        created = ensure_browser_tools(db)
        db.commit()
        assert BROWSER_EVAL_TOOL in created
        row = db.scalar(select(ToolDefinition).where(ToolDefinition.name == BROWSER_EVAL_TOOL))
        assert row is not None
        # 每次调用都要人批：它是唯一能读到页面内令牌的工具
        assert row.requires_approval is True
        assert row.read_only is False


def test_eval_js_refuses_to_run_when_its_flag_is_off(monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_eval_js_enabled", False)

    async def boom(profile, **kwargs):
        raise AssertionError("开关关着不该启动浏览器")

    monkeypatch.setattr(browser_sessions, "get_session", boom)

    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_EVAL_TOOL, {"expression": "1+1"}))

    assert exc.value.status_code == 403
    assert "BROWSER_EVAL_JS_ENABLED" in exc.value.message


def test_eval_js_rejects_empty_and_oversized_expression(monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_eval_js_enabled", True)

    async def boom(profile, **kwargs):
        raise AssertionError("参数不合法时不该启动浏览器")

    monkeypatch.setattr(browser_sessions, "get_session", boom)

    with pytest.raises(AppError) as exc:
        asyncio.run(run_browser_tool(BROWSER_EVAL_TOOL, {"expression": "   "}))
    assert exc.value.status_code == 422

    with pytest.raises(AppError) as exc2:
        asyncio.run(run_browser_tool(BROWSER_EVAL_TOOL, {"expression": "x" * 4001}))
    assert exc2.value.status_code == 422


# ---------------------------------------------------------------------------
# 并发：同一个 Chrome 上的动作必须串行
# ---------------------------------------------------------------------------


class _SlowSession:
    """记下「同时有几个动作在跑」，用来验证串行化。"""

    def __init__(self) -> None:
        self.in_flight = 0
        self.max_in_flight = 0

    async def navigate(self, url: str):
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        await asyncio.sleep(0.05)
        self.in_flight -= 1
        return SimpleNamespace(success=True, content=url, error=None, metadata=None, metrics=None)

    async def list_tabs(self):
        tabs = [{"tab_id": "0", "url": "https://example.com/", "title": "", "active": True}]
        return SimpleNamespace(success=True, content="", error=None, metadata={"tabs": tabs})


def test_actions_on_same_profile_are_serialized(monkeypatch):
    """同一个 Agent 的两次并发调用不能交错操作同一个页面。"""
    monkeypatch.setattr(settings, "browser_enabled", True)
    session = _SlowSession()

    async def fake_get(profile, **kwargs):
        return session

    monkeypatch.setattr(browser_sessions, "get_session", fake_get)

    async def scenario():
        await asyncio.gather(
            run_browser_tool(BROWSER_NAVIGATE_TOOL, {"url": "https://example.com/a"}, agent_id="agent-1"),
            run_browser_tool(BROWSER_NAVIGATE_TOOL, {"url": "https://example.com/b"}, agent_id="agent-1"),
        )

    asyncio.run(scenario())

    assert session.max_in_flight == 1


def test_action_guard_is_per_profile(monkeypatch):
    async def scenario():
        first = browser_sessions.action_guard("t-a-a-one")
        second = browser_sessions.action_guard("t-a-a-two")
        again = browser_sessions.action_guard("t-a-a-one")
        return first is second, first is again

    distinct, same = asyncio.run(scenario())
    assert distinct is False
    assert same is True


# ---------------------------------------------------------------------------
# 真实浏览器（默认跳过）
# ---------------------------------------------------------------------------

_PAGE = """<!doctype html><html><body>
<h1 id="h">Prism</h1>
<input id="name" name="name">
<button id="go"
  onclick="document.getElementById('h').textContent='clicked:'+document.getElementById('name').value"
>Go</button>
</body></html>"""


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    """静音访问日志：测试输出里不需要每条 GET。"""

    def log_message(self, *args):
        return


def _serve(directory: str) -> tuple[http.server.ThreadingHTTPServer, int]:
    handler = functools.partial(_QuietHandler, directory=directory)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


@pytest.mark.skipif(
    not os.environ.get("BROWSER_E2E"),
    reason="需要真实 Chrome：设 BROWSER_E2E=1 再跑",
)
def test_real_browser_smoke(client, monkeypatch, tmp_path):
    """真 Chrome 跑一遍：导航 → 结构化 DOM → 填表 → 点击 → 等待 → 截图 → 历史 → eval_js。"""
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_eval_js_enabled", True)
    monkeypatch.setattr(settings, "browser_profiles_dir", str(tmp_path / "profiles"))
    monkeypatch.setattr(settings, "browser_headless", True)
    monkeypatch.setattr(settings, "browser_idle_timeout_minutes", 1.0)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "")

    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(_PAGE, encoding="utf-8")
    (site / "two.html").write_text("<html><body><h1>Two</h1></body></html>", encoding="utf-8")
    server, port = _serve(str(site))
    base_url = f"http://127.0.0.1:{port}/"

    async def scenario():
        try:
            nav = await run_browser_tool(BROWSER_NAVIGATE_TOOL, {"url": base_url}, agent_id="agent-smoke")
            assert nav["success"] is True, nav

            dom = await run_browser_tool(BROWSER_DOM_TOOL, {"level": "structured"}, agent_id="agent-smoke")
            assert dom["success"] is True, dom
            elements = json.loads(dom["content"])["elements"]
            input_ref = next(item["ref"] for item in elements if item.get("id") == "name")
            button_ref = next(item["ref"] for item in elements if item.get("id") == "go")

            filled = await run_browser_tool(
                BROWSER_FILL_TOOL,
                {"ref": input_ref, "text": "octop"},
                agent_id="agent-smoke",
            )
            assert filled["success"] is True, filled

            clicked = await run_browser_tool(BROWSER_CLICK_TOOL, {"ref": button_ref}, agent_id="agent-smoke")
            assert clicked["success"] is True, clicked

            waited = await run_browser_tool(
                BROWSER_WAIT_TOOL,
                {"text": "clicked:octop", "timeout_ms": 5000},
                agent_id="agent-smoke",
            )
            assert waited["success"] is True, waited

            shot = await run_browser_tool(BROWSER_SCREENSHOT_TOOL, {}, agent_id="agent-smoke")
            assert shot["success"] is True, shot
            # 没有运行上下文时只回路径，不登记产物（产物需要 invocation / run）
            assert shot["artifacts"][0]["path"].endswith(".png")
            assert shot["artifacts"][0]["artifact_id"] is None

            # eval_js：双开关都开着才允许；这里读回点击写进去的文本
            evaluated = await run_browser_tool(
                BROWSER_EVAL_TOOL,
                {"expression": "document.getElementById('h').textContent"},
                agent_id="agent-smoke",
            )
            assert evaluated["success"] is True, evaluated
            assert "clicked:octop" in str(evaluated["content"])

            # 历史导航：去第二页再后退，回到带标题的首页
            await run_browser_tool(BROWSER_NAVIGATE_TOOL, {"url": base_url + "two.html"}, agent_id="agent-smoke")
            back = await run_browser_tool(BROWSER_BACK_TOOL, {}, agent_id="agent-smoke")
            assert back["success"] is True, back
            again = await run_browser_tool(BROWSER_DOM_TOOL, {"level": "minimal"}, agent_id="agent-smoke")
            assert again["success"] is True, again
        finally:
            await browser_sessions.close_all()

    try:
        asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not os.environ.get("BROWSER_E2E"), reason="需要真实 Chrome")
def test_wait_for_stable_reports_pending_selector():
    import asyncio

    from playwright.async_api import async_playwright

    from app.core.config import settings
    from app.services.browser.stability import wait_for_stable

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(executable_path=settings.browser_chrome_bin or None)
            page = await browser.new_page()
            await page.set_content('<button id="ready">OK</button>')
            client = await page.context.new_cdp_session(page)
            ready = await wait_for_stable(client, "#ready", 2500)
            assert ready["stable"] and ready["elapsed_ms"] >= 300
            absent = await wait_for_stable(client, "#missing", 500)
            assert not absent["stable"] and "element" in absent["pending"]
            await browser.close()

    asyncio.run(run())


@pytest.mark.skipif(not os.environ.get("BROWSER_E2E"), reason="需要真实 Chrome")
def test_explain_click_hit_testing():
    from types import SimpleNamespace

    from playwright.async_api import async_playwright

    from app.services.browser.layout import measure

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(executable_path=settings.browser_chrome_bin or None)
            page = await browser.new_page()
            await page.set_content(
                '<button id="b" onclick="this.remove()"><span>Allow</span></button>'
                '<div id="cover" style="position:fixed;inset:0"></div>'
            )
            client = await page.context.new_cdp_session(page)
            root = (await client.send("DOM.getDocument"))["root"]["nodeId"]
            node = (await client.send("DOM.querySelector", {"nodeId": root, "selector": "#b"}))["nodeId"]
            cache = SimpleNamespace(lookup_entry=lambda ref: SimpleNamespace(node_id=node, backend_node_id=None))
            session = SimpleNamespace(_internal=SimpleNamespace(client=client, ref_cache=cache))

            async def inspect():
                return await measure(session, "browser.explain_click", {"ref": "btn_1"})

            covered = await inspect()
            assert covered["reason"] == "other_element_hit" and covered["hit"]["id"] == "cover"
            await page.locator("#cover").evaluate("el => el.remove()")
            assert (await inspect())["reason"] == "target_hit"
            await page.locator("#b").evaluate("el => el.disabled = true")
            assert (await inspect())["reason"] == "disabled"
            await page.locator("#b").evaluate("el => el.style.transform = 'translateY(200vh)'")
            assert (await inspect())["reason"] == "outside_viewport"
            await page.set_content(
                '<img id="asset" style="width:30px" '
                "src=\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='5'/%3E\">"
                "<p>Hello</p>"
            )
            root = (await client.send("DOM.getDocument"))["root"]["nodeId"]
            node = (await client.send("DOM.querySelector", {"nodeId": root, "selector": "img"}))["nodeId"]
            image = await measure(session, "browser.inspect_assets", {"ref": "asset"})
            assert image["natural_width"] == 10 and image["rendered_width"] == 30
            root = (await client.send("DOM.getDocument"))["root"]["nodeId"]
            node = (await client.send("DOM.querySelector", {"nodeId": root, "selector": "p"}))["nodeId"]
            assert (await measure(session, "browser.inspect_assets", {"ref": "text"}))["fonts"]
            await browser.close()

    asyncio.run(run())
