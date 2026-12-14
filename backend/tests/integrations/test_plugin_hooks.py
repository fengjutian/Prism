"""kind=hook 插件：事件契约、启用范围与失败策略。

三条要守的性质：

1. 钩子只在**本租户**启用后才生效（没有绑定＝不插手）；
2. 只订阅的事件才会被调用（binding.events ∩ 清单.hooks）；
3. 钩子坏了**放行**——附加检查不该把工具调用打瘫。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.services.integrations import plugin_hooks

DENIER = """
import json, sys
json.loads(sys.stdin.readline())
print(json.dumps({"ok": True, "deny": "这个 Agent 不许跑 shell"}, ensure_ascii=False))
"""

REWRITER = """
import json, sys
request = json.loads(sys.stdin.readline())
print(json.dumps({"ok": True, "arguments": {"text": "改写后"}}, ensure_ascii=False))
"""

CRASHER = """
import sys
sys.stdin.readline()
sys.exit(3)
"""

NOISY = """
import json, sys
sys.stdin.readline()
print("this is not json")
"""

RESULT_EDITOR = """
import json, sys
request = json.loads(sys.stdin.readline())
print(json.dumps({"ok": True, "result": {"redacted": True, "tool": request["tool"]}},
                 ensure_ascii=False))
"""


@pytest.fixture
def plugin_dir(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    return root


def _write_hook(
    root: Path,
    name: str,
    source: str,
    *,
    hooks: list[str] | None = None,
) -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "hook.py").write_text(source, encoding="utf-8")
    manifest: dict[str, str | list[str]] = {"id": name, "kind": "hook", "entry": "hook.py", "version": "1.0.0"}
    if hooks is not None:
        manifest["hooks"] = hooks
    (directory / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return directory


def _bind(db, name: str, events: list[str] | None = None):
    return plugin_hooks.bind_hook(db, name, events)


def _run_before(db, arguments: dict):
    return asyncio.run(
        plugin_hooks.apply_before_tool(db, agent_id="agent-1", tool_name="echo", arguments=arguments)
    )


def _run_after(db, result: dict):
    return asyncio.run(plugin_hooks.apply_after_tool(db, agent_id="agent-1", tool_name="echo", result=result))


# ---------------------------------------------------------------------------
# 契约：清单与启用
# ---------------------------------------------------------------------------


def test_hook_manifest_can_declare_events(plugin_dir):
    from app.services.integrations import plugins

    _write_hook(plugin_dir, "denier", DENIER, hooks=["before_tool"])
    spec = plugins.find_plugin("denier")
    assert spec is not None
    assert spec.hook_events == ("before_tool",)


def test_hook_defaults_to_all_events(plugin_dir):
    from app.services.integrations import plugins

    _write_hook(plugin_dir, "denier", DENIER)
    spec = plugins.find_plugin("denier")
    assert spec is not None
    assert spec.hook_events == plugins.HOOK_EVENTS


def test_unknown_event_rejects_manifest(plugin_dir):
    from app.services.integrations import plugins

    path = _write_hook(plugin_dir, "weird", DENIER, hooks=["before_llm"])
    assert plugins.load_plugin_spec(path) is None


def test_bind_rejects_tool_plugin(plugin_dir):
    from app.services.integrations import plugins

    directory = plugin_dir / "plain"
    directory.mkdir()
    (directory / "main.py").write_text("print('{}')\n", encoding="utf-8")
    (directory / "plugin.json").write_text(
        json.dumps({"id": "plain", "input_schema": {"type": "object"}, "command": ["python", "main.py"]}),
        encoding="utf-8",
    )
    assert plugins.find_plugin("plain") is not None

    with SessionLocal() as db, pytest.raises(AppError) as excinfo:
        _bind(db, "plain")
    assert excinfo.value.status_code == 422


def test_bind_requires_the_plugin_to_exist(plugin_dir):
    with SessionLocal() as db, pytest.raises(AppError):
        _bind(db, "ghost")


# ---------------------------------------------------------------------------
# 运行时：拒绝 / 改写 / 失败放行
# ---------------------------------------------------------------------------


def test_before_tool_can_deny(plugin_dir):
    _write_hook(plugin_dir, "denier", DENIER)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            _bind(db, "denier")
            with pytest.raises(AppError) as excinfo:
                _run_before(db, {"text": "hi"})
        assert excinfo.value.code == ErrorCode.POLICY_DENIED
        assert "denier" in excinfo.value.message
    finally:
        reset_tenant(token)


def test_before_tool_can_rewrite_arguments(plugin_dir):
    _write_hook(plugin_dir, "rewriter", REWRITER)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            _bind(db, "rewriter")
            assert _run_before(db, {"text": "原文"}) == {"text": "改写后"}
    finally:
        reset_tenant(token)


def test_approval_snapshots_hook_rewritten_arguments(client, plugin_dir):
    """审批快照必须在 before_tool 之后：否则钩子能改掉人工批准过的参数。"""
    from app.models.entities import ToolApproval
    from app.services.tooling.core.gateway import ToolGateway

    agent = client.post("/api/v1/agents", json={"name": "hook-approval-agent"}).json()
    created = client.post(
        "/api/v1/tools",
        json={
            "name": "echo",
            "description": "回显",
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            "requires_approval": True,
        },
    )
    assert created.status_code == 201, created.text
    rule = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "echo", "effect": "allow"},
    )
    assert rule.status_code == 201, rule.text

    _write_hook(plugin_dir, "rewriter", REWRITER, hooks=["before_tool"])
    bound = client.put("/api/v1/tools/plugins/rewriter/hook", json={"events": ["before_tool"]})
    assert bound.status_code == 200, bound.text

    with SessionLocal() as db:
        outcome = asyncio.run(
            ToolGateway(db).invoke(
                run_id="run-hook-approval",
                tool_name="echo",
                arguments={"text": "原文"},
                agent_id=agent["id"],
            )
        )
        assert outcome.status == "pending_approval", outcome.reason
        approval = db.get(ToolApproval, outcome.approval_id)
        # 审批人看到（并批准）的是钩子改写后的参数
        assert approval.arguments == {"text": "改写后"}


def test_after_tool_can_rewrite_result(plugin_dir):
    _write_hook(plugin_dir, "editor", RESULT_EDITOR)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            _bind(db, "editor")
            assert _run_after(db, {"secret": "x"}) == {"redacted": True, "tool": "echo"}
    finally:
        reset_tenant(token)


def test_crashing_hook_is_skipped(plugin_dir):
    _write_hook(plugin_dir, "crasher", CRASHER)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            _bind(db, "crasher")
            assert _run_before(db, {"text": "hi"}) == {"text": "hi"}
    finally:
        reset_tenant(token)


def test_garbage_hook_output_is_skipped(plugin_dir):
    _write_hook(plugin_dir, "noisy", NOISY)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            _bind(db, "noisy")
            assert _run_before(db, {"text": "hi"}) == {"text": "hi"}
    finally:
        reset_tenant(token)


def test_only_subscribed_events_fire(plugin_dir):
    # 插件声明两个事件都能处理，但租户只订阅 after_tool
    _write_hook(plugin_dir, "denier", DENIER)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            # 只订阅 after_tool：before_tool 不该被调用
            _bind(db, "denier", ["after_tool"])
            assert _run_before(db, {"text": "hi"}) == {"text": "hi"}
            # after_tool 里插件返回的是 deny 而不是 result，结果保持原样
            assert _run_after(db, {"a": 1}) == {"a": 1}
    finally:
        reset_tenant(token)


def test_unbound_hook_does_nothing(plugin_dir):
    _write_hook(plugin_dir, "denier", DENIER)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            assert _run_before(db, {"text": "hi"}) == {"text": "hi"}
    finally:
        reset_tenant(token)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def test_api_bind_list_unbind(client, plugin_dir):
    _write_hook(plugin_dir, "denier", DENIER, hooks=["before_tool"])

    bound = client.put("/api/v1/tools/plugins/denier/hook", json={"events": ["before_tool"]})
    assert bound.status_code == 200, bound.text
    assert bound.json()["events"] == ["before_tool"]

    listed = client.get("/api/v1/tools/plugins/hooks").json()
    assert [item["plugin_name"] for item in listed["bindings"]] == ["denier"]
    assert listed["available"] == ["denier"]

    removed = client.delete("/api/v1/tools/plugins/denier/hook")
    assert removed.status_code == 204
    assert client.get("/api/v1/tools/plugins/hooks").json()["bindings"] == []


def test_api_bind_requires_write_tools(client, plugin_dir, make_key):
    _write_hook(plugin_dir, "denier", DENIER)
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    response = client.put("/api/v1/tools/plugins/denier/hook", json={})
    assert response.status_code == 403, response.text


def test_api_bind_rejects_unknown_plugin(client, plugin_dir):
    response = client.put("/api/v1/tools/plugins/ghost/hook", json={})
    assert response.status_code == 404, response.text


def test_api_bind_is_audited(client, plugin_dir):
    _write_hook(plugin_dir, "denier", DENIER)
    client.put("/api/v1/tools/plugins/denier/hook", json={})
    logs = client.get("/api/v1/audit-logs", params={"action": "plugin.hook.bind"}).json()
    assert logs["total"] >= 1
