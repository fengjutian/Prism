"""受控调用网关：治理流水线的端到端行为。

覆盖顺序断言：未注册 → 参数不合法 → 策略拒绝 → 执行失败，每一步都留痕。
"""

import sqlite3
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.api.v1.governance.network_events import _cursor_for_event, _fetch_events
from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import engine
from app.models.base import now_utc
from app.services.browser.tools import BROWSER_TOOLS
from app.services.governance.policy import PolicyEngine
from app.services.tooling.core import gateway as tool_gateway


def _invoke(client, agent, tool_name, arguments, **extra):
    return client.post(
        f"/api/v1/agents/{agent['id']}/tools/{tool_name}/invoke",
        json={"arguments": arguments, **extra},
    )


def test_allowed_invocation_succeeds(client, agent, allow_echo):
    response = _invoke(client, agent, "echo", {"text": "hello"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["allowed"] is True
    assert body["result"] == {"text": "hello"}
    assert body["run_id"].startswith("run_")
    assert body["invocation_id"]


def test_web_tool_releases_sqlite_write_lock_before_fetch(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "web_fetch_enabled", True)
    response = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "web_fetch", "effect": "allow", "priority": 100},
    )
    assert response.status_code == 201

    async def fetch_with_concurrent_writer(tool_name, _arguments, **_kwargs):
        assert tool_name == "web_fetch"
        with closing(sqlite3.connect(engine.url.database, timeout=0)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.rollback()
        return {"text": "example"}

    monkeypatch.setattr(tool_gateway, "run_web_tool", fetch_with_concurrent_writer)
    response = _invoke(client, agent, "web_fetch", {"url": "https://example.com"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "succeeded"


def test_invocation_records_conversation(client, agent, conversation, allow_echo):
    response = _invoke(client, agent, "echo", {"text": "hi"}, conversation_id=conversation["id"])
    run_id = response.json()["run_id"]

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": run_id}).json()
    assert invocations["total"] == 1
    assert invocations["items"][0]["conversation_id"] == conversation["id"]
    assert invocations["items"][0]["status"] == "succeeded"


def test_unregistered_tool_is_denied(client, agent):
    response = _invoke(client, agent, "nope", {})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "denied"
    assert body["allowed"] is False
    assert body["error_code"] == "tool_not_found"


def test_disabled_tool_is_denied(client, agent, allow_echo, echo_tool):
    client.patch(f"/api/v1/tools/{echo_tool['id']}", json={"enabled": False})

    body = _invoke(client, agent, "echo", {"text": "hi"}).json()
    assert body["status"] == "denied"
    assert body["error_code"] == "tool_disabled"


def test_arguments_must_match_schema(client, agent, allow_echo):
    body = _invoke(client, agent, "echo", {"text": 123}).json()

    assert body["status"] == "denied"
    assert body["error_code"] == "tool_arguments_invalid"


def test_missing_required_argument_is_denied(client, agent, allow_echo):
    body = _invoke(client, agent, "echo", {}).json()

    assert body["status"] == "denied"
    assert body["error_code"] == "tool_arguments_invalid"


def test_extra_argument_is_denied(client, agent, allow_echo):
    body = _invoke(client, agent, "echo", {"text": "hi", "extra": 1}).json()

    assert body["status"] == "denied"
    assert body["error_code"] == "tool_arguments_invalid"


def test_policy_deny_by_default(client, agent, echo_tool):
    """没有 allow 规则时，即使工具已注册且参数合法也必须拒绝。"""
    body = _invoke(client, agent, "echo", {"text": "hi"}).json()

    assert body["status"] == "denied"
    assert body["error_code"] == "policy_denied"


def test_explicit_deny_rule_wins(client, agent, allow_echo):
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "echo", "effect": "deny", "priority": 200},
    )

    body = _invoke(client, agent, "echo", {"text": "hi"}).json()
    assert body["status"] == "denied"
    assert body["error_code"] == "policy_denied"


def test_directory_isolation_defers_supported_browser_tools_to_policy(monkeypatch):
    db = Mock()
    db.get.return_value = SimpleNamespace(directory_guard_enabled=False, local_directory_access="edit")
    engine = PolicyEngine(db)
    decision = Mock()
    monkeypatch.setattr(engine, "evaluate", decision)

    for spec in BROWSER_TOOLS:
        name = spec.name
        if name == "browser.eval_js":
            continue
        tool = SimpleNamespace(name=name, execution_type="builtin")
        assert engine.evaluate_tool(agent_id="agent", tool=tool) is decision.return_value
        decision.assert_called_with(agent_id="agent", tool_name=name)

    decision.reset_mock()
    tool = SimpleNamespace(name="browser.eval_js", execution_type="builtin")
    assert not engine.evaluate_tool(agent_id="agent", tool=tool).allowed
    decision.assert_not_called()


@pytest.mark.parametrize("source", ["off", "deployment", "agent"])
def test_executor_tool_fails_explicitly_when_disabled(client, agent, monkeypatch, source):
    """executor 工具默认不可用；失败要显式报 executor_not_available，而不是假装成功。"""
    monkeypatch.setattr(settings, "executor_enabled", False)
    restricted = source != "off"
    monkeypatch.setattr(
        settings,
        "local_directory_restricted_agents",
        [agent["id"]] if source == "deployment" else [],
    )
    if source == "agent":
        response = client.patch(f"/api/v1/agents/{agent['id']}", json={"directory_guard_enabled": True})
        assert response.status_code == 200
        assert response.json()["directory_guard_enabled"] is True

    created = client.post(
        "/api/v1/tools",
        json={
            "name": "run_code",
            "execution_type": "executor",
            "config": {"runtime": "shell"},
            "input_schema": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    )
    assert created.status_code == 201, created.text
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "run_code", "effect": "allow"},
    )

    body = _invoke(client, agent, "run_code", {"command": "echo hi"}).json()
    assert body["status"] == ("denied" if restricted else "failed")
    assert body["error_code"] == ("policy_denied" if restricted else "executor_not_available")
    tools = client.get(f"/api/v1/agents/{agent['id']}/tools").json()["items"]
    tool = next(item for item in tools if item["name"] == "run_code")
    assert tool["allowed"] is not restricted
    if restricted:
        monkeypatch.setattr(settings, "executor_enabled", True)
        monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")
        monkeypatch.setattr(settings, "executor_network_mode", "none")
        tools = client.get(f"/api/v1/agents/{agent['id']}/tools").json()["items"]
        assert next(item for item in tools if item["name"] == "run_code")["allowed"] is True
        monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
        tools = client.get(f"/api/v1/agents/{agent['id']}/tools").json()["items"]
        assert next(item for item in tools if item["name"] == "run_code")["allowed"] is False


def test_executor_network_violations_are_audited(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "executor_enabled", True)
    created = client.post(
        "/api/v1/tools",
        json={
            "name": "run_code_audit",
            "execution_type": "executor",
            "config": {"runtime": "shell"},
            "input_schema": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    )
    assert created.status_code == 201, created.text
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "run_code_audit", "effect": "allow"},
    )

    async def fake_execute(*args, **kwargs):
        return {
            "exit_code": 0,
            "violations": [
                {
                    "time": "2026-01-01T00:00:00Z",
                    "protocol": "http",
                    "method": "GET",
                    "user": "job-audit",
                    "host": "denied.example",
                    "port": 443,
                    "reason": "not-allowlisted",
                }
            ],
        }

    monkeypatch.setattr(tool_gateway, "execute_tool", fake_execute)
    body = _invoke(client, agent, "run_code_audit", {"command": "echo hi"}).json()
    assert body["status"] == "succeeded"
    assert body["result"]["violations"][0]["host"] == "denied.example"

    audits = client.get(
        "/api/v1/audit-logs",
        params={"run_id": body["run_id"], "action": "network.egress.denied"},
    ).json()
    assert audits["total"] == 1
    entry = audits["items"][0]
    assert entry["decision"] == "deny"
    assert entry["resource"] == "tool:run_code_audit"
    assert entry["reason"] == "出口代理拒绝网络目标"
    assert entry["detail"]["count"] == 1
    assert entry["detail"]["violations"][0]["host"] == "denied.example"

    events = client.get(
        "/api/v1/network-egress-events",
        params={"run_id": body["run_id"], "host": "denied.example", "tool_name": "run_code_audit"},
    ).json()
    assert events["total"] == 1
    event = events["items"][0]
    assert event["host"] == "denied.example"
    assert event["port"] == 443
    assert event["job_id"] == "job-audit"
    assert event["tool_name"] == "run_code_audit"
    assert event["audit_log_id"] == entry["id"]

    tenant_token = set_tenant("default")
    try:
        payloads, _, _ = _fetch_events(
            now_utc() - timedelta(seconds=1),
            "",
            host="denied.example",
            tool_name="run_code_audit",
        )
        empty, _, _ = _fetch_events(
            now_utc() - timedelta(seconds=1),
            "",
            host="other.example",
        )
        cursor = _cursor_for_event(event["id"])
    finally:
        reset_tenant(tenant_token)
    assert any(payload["id"] == event["id"] for payload in payloads)
    assert not empty
    assert cursor is not None and cursor[1] == event["id"]


def test_registered_tool_without_implementation_cannot_run(client, agent):
    """安全性质：注册 ≠ 获得执行能力。"""
    client.post("/api/v1/tools", json={"name": "shell", "execution_type": "builtin"})
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "shell", "effect": "allow"},
    )

    body = _invoke(client, agent, "shell", {}).json()
    assert body["status"] == "failed"
    assert body["error_code"] == "tool_execution_failed"


def test_current_time_tool(client, agent):
    client.post("/api/v1/tools", json={"name": "current_time", "description": "当前时间"})
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "current_time", "effect": "allow"},
    )

    body = _invoke(client, agent, "current_time", {}).json()
    assert body["status"] == "succeeded"
    assert "utc" in body["result"]


def test_denied_invocation_still_persisted_and_audited(client, agent):
    body = _invoke(client, agent, "echo", {"text": "hi"}).json()
    run_id = body["run_id"]

    # 被拒绝也要有调用记录
    invocations = client.get("/api/v1/tool-invocations", params={"run_id": run_id}).json()
    assert invocations["total"] == 1
    assert invocations["items"][0]["status"] == "denied"
    assert invocations["items"][0]["error_code"] == "tool_not_found"

    # 且审计里有 deny 决策
    audits = client.get("/api/v1/audit-logs", params={"run_id": run_id}).json()
    assert audits["total"] >= 1
    assert audits["items"][0]["decision"] == "deny"
    assert audits["items"][0]["action"] == "tool.invoke"


def test_allowed_invocation_is_audited_before_execution(client, agent, allow_echo):
    run_id = _invoke(client, agent, "echo", {"text": "hi"}).json()["run_id"]

    audits = client.get("/api/v1/audit-logs", params={"run_id": run_id}).json()
    assert audits["total"] == 1
    entry = audits["items"][0]
    assert entry["decision"] == "allow"
    assert entry["resource"] == "tool:echo"
    assert entry["actor"] == f"agent:{agent['id']}"
    # 审计只记参数名，不记参数值
    assert entry["detail"]["argument_keys"] == ["text"]
    assert "hi" not in str(entry["detail"])


def test_failed_execution_adds_second_audit_event(client, agent):
    client.post("/api/v1/tools", json={"name": "shell", "execution_type": "builtin"})
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "shell", "effect": "allow"},
    )

    run_id = _invoke(client, agent, "shell", {}).json()["run_id"]

    audits = client.get("/api/v1/audit-logs", params={"run_id": run_id}).json()
    actions = {entry["action"] for entry in audits["items"]}
    assert actions == {"tool.invoke", "tool.execute.failed"}


def test_invoke_for_missing_agent_returns_404(client):
    response = client.post("/api/v1/agents/nope/tools/echo/invoke", json={"arguments": {"text": "hi"}})
    assert response.status_code == 404


def test_invoke_with_missing_conversation_returns_404(client, agent, allow_echo):
    response = _invoke(client, agent, "echo", {"text": "hi"}, conversation_id="nope")
    assert response.status_code == 404


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}])
def test_invocation_list_validates_paging(client, params):
    assert client.get("/api/v1/tool-invocations", params=params).status_code == 422
