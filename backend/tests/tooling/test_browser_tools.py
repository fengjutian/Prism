"""`browser.*` 工具：规格、注册、隔离与执行分派。

这里**不**启动 Chrome：真正的浏览器行为放在 `test_real_browser_smoke`，
需要 `BROWSER_E2E=1` 和本机 Chrome，默认跳过。理由是没有浏览器的 CI 上
「拉起 Chromium」既慢又不稳定，而这些用例要守住的是宿主接线，不是 CDP。
"""

from __future__ import annotations

import asyncio
import os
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
    BROWSER_DOM_TOOL,
    BROWSER_NAVIGATE_TOOL,
    BROWSER_SCREENSHOT_TOOL,
    BROWSER_TOOL_NAMES,
    BROWSER_TOOLS,
    DOM_LEVELS,
    _host_allowed,
    ensure_browser_tools,
    run_browser_tool,
)
from app.services.governance.policy import PolicyEngine
from app.services.tooling import tool_executor
from app.services.tooling.tool_offload import DEFAULT_ALLOWED_TOOLS
from app.services.tooling.tool_registry import assert_valid_schema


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
        assert tool.read_only is True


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
        assert all(row.enabled and row.read_only for row in rows.values())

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
# 真实浏览器（默认跳过）
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("BROWSER_E2E"),
    reason="需要真实 Chrome：设 BROWSER_E2E=1 再跑",
)
def test_real_browser_smoke(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_profiles_dir", str(tmp_path / "profiles"))
    monkeypatch.setattr(settings, "browser_headless", True)
    monkeypatch.setattr(settings, "browser_idle_timeout_minutes", 1.0)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "")

    async def scenario():
        try:
            nav = await run_browser_tool(
                BROWSER_NAVIGATE_TOOL, {"url": "https://example.com"}, agent_id="agent-smoke"
            )
            assert nav["success"] is True, nav

            dom = await run_browser_tool(BROWSER_DOM_TOOL, {"level": "minimal"}, agent_id="agent-smoke")
            assert dom["success"] is True, dom
            assert "example" in str(dom["content"]).lower()

            shot = await run_browser_tool(BROWSER_SCREENSHOT_TOOL, {}, agent_id="agent-smoke")
            assert shot["success"] is True, shot
            # 没有运行上下文时只回路径，不登记产物（产物需要 invocation / run）
            assert shot["artifacts"][0]["path"].endswith(".png")
            assert shot["artifacts"][0]["artifact_id"] is None
        finally:
            await browser_sessions.close_all()

    asyncio.run(scenario())
