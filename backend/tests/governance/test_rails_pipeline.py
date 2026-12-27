"""声明式 rail 管线：deny-overrides、逐 rail 失败策略、模型 rail 治理。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.governance import guardrails


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)


def _policy(client, **payload) -> dict:
    response = client.post("/api/v1/guardrails/policies", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _model_policy(client, name: str, **overrides) -> dict:
    payload = {
        "name": name,
        "direction": "input",
        "action": "block",
        "kind": "model",
        "config": {"prompt": "判断内容是否包含攻击性言论。"},
        "model": "guard-model",
        "enabled": True,
    }
    payload.update(overrides)
    return _policy(client, **payload)


def _fake_model(text: str):
    async def fake(db, *, model, messages, tenant_id):
        return SimpleNamespace(text=text)

    return fake


def test_deny_overrides_across_rails(client, monkeypatch):
    _enable(monkeypatch)
    _policy(
        client,
        name="只记录",
        direction="input",
        action="log",
        rules=[{"name": "foo", "pattern": "foo"}],
    )
    _policy(
        client,
        name="拦截",
        direction="input",
        action="block",
        rules=[{"name": "bar", "pattern": "bar"}],
    )
    with SessionLocal() as db:
        result = guardrails.check(db, "foo bar", "input")
    assert result.action == "block"
    assert {hit.policy_name for hit in result.hits} == {"只记录", "拦截"}
    assert {entry["rail"] for entry in result.trace} >= {"只记录", "拦截"}


def test_per_rail_failure_policy(client, monkeypatch):
    _enable(monkeypatch)
    _policy(
        client,
        name="失败即拦截",
        direction="knowledge",
        action="log",
        failure_policy="fail_closed",
        rules=[{"name": "x", "pattern": "x"}],
    )

    def broken(pattern: str, flags: str):
        raise RuntimeError("boom")

    monkeypatch.setattr(guardrails, "_compile", broken)
    with SessionLocal() as db:
        blocked = guardrails.check_surface(db, "任意内容", "knowledge")
    assert blocked.blocked is True

    policy = client.get("/api/v1/guardrails/policies").json()
    target = next(item for item in policy if item["name"] == "失败即拦截")
    client.patch(f"/api/v1/guardrails/policies/{target['id']}", json={"failure_policy": "fail_open"})
    with SessionLocal() as db:
        passed = guardrails.check_surface(db, "任意内容", "knowledge")
    assert passed.blocked is False
    assert passed.action == "log"


def test_model_policy_crud_and_validation(client):
    created = _model_policy(client, "模型审核")
    assert created["kind"] == "model"
    assert created["model"] == "guard-model"
    assert created["rules"] == []
    assert created["config"]["prompt"].startswith("判断内容")

    assert (
        client.post(
            "/api/v1/guardrails/policies",
            json={
                "name": "空规则正则",
                "direction": "input",
                "action": "block",
                "rules": [],
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/guardrails/policies",
            json={
                "name": "数据面模型",
                "direction": "knowledge",
                "action": "block",
                "kind": "model",
                "model": "guard-model",
                "config": {"prompt": "x"},
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/guardrails/policies",
            json={
                "name": "模型脱敏",
                "direction": "input",
                "action": "redact",
                "kind": "model",
                "model": "guard-model",
                "config": {"prompt": "x"},
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/guardrails/policies",
            json={
                "name": "缺提示词",
                "direction": "input",
                "action": "block",
                "kind": "model",
                "model": "guard-model",
                "config": {},
            },
        ).status_code
        == 422
    )

    rail_types = client.get("/api/v1/guardrails/rail-types").json()
    assert rail_types["stages"]["tool_result"] == "execution"
    assert "model" in rail_types["kinds"]


def test_model_rail_blocks_input(client, monkeypatch):
    _enable(monkeypatch)
    _model_policy(client, "模型输入拦截")
    monkeypatch.setattr(
        guardrails,
        "_invoke_guardrail_model",
        _fake_model('{"block": true, "rule": "攻击性言论"}'),
    )
    agent = client.post("/api/v1/agents", json={"name": "模型 rail Agent"}).json()
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "一段被模型判定为违规的内容"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "guardrail_blocked"
    events = client.get("/api/v1/guardrails/events?direction=input").json()["items"]
    assert events and events[0]["rule"] == "攻击性言论"


def test_model_rail_failure_policy_is_per_rail(client, monkeypatch):
    _enable(monkeypatch)
    _model_policy(client, "模型失败放行", action="log", failure_policy="fail_open")
    _model_policy(client, "模型失败拦截", failure_policy="fail_closed")

    async def broken(db, *, model, messages, tenant_id):
        raise RuntimeError("model down")

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", broken)

    with SessionLocal() as db:
        # 两条策略同时存在：fail-closed 的 rail 失败即拦截，deny-overrides 压过放行。
        result = asyncio.run(guardrails.acheck(db, "hello", "input"))
    assert result.blocked is True
    assert any(hit.rule == "engine_error" for hit in result.hits)


def test_sync_check_does_not_silently_skip_model_rail(client, monkeypatch):
    _enable(monkeypatch)
    _model_policy(client, "仅模型拦截", failure_policy="fail_closed")
    with SessionLocal() as db:
        result = guardrails.check(db, "hello", "input")
    assert result.blocked is True
    assert any(hit.rule == "engine_error" for hit in result.hits)


def test_simulate_returns_trace(client, monkeypatch):
    _enable(monkeypatch)
    _policy(
        client,
        name="模拟策略",
        direction="input",
        action="log",
        rules=[{"name": "foo", "pattern": "foo"}],
    )
    response = client.post("/api/v1/guardrails/simulate", json={"text": "foo", "direction": "input"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["action"] == "log"
    assert any(entry["rail"] == "模拟策略" for entry in body["trace"])


def test_simulate_model_rail_requires_write_policy(client, monkeypatch, make_key):
    _enable(monkeypatch)
    viewer = make_key("viewer")

    async def fake(db, *, model, messages, tenant_id):
        return SimpleNamespace(text='{"block": false, "rule": "ok"}')

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    headers = {"Authorization": f"Bearer {viewer}"}
    local = client.post(
        "/api/v1/guardrails/simulate",
        json={"text": "hello", "direction": "input"},
        headers=headers,
    )
    assert local.status_code == 200, local.text
    _model_policy(client, "模拟模型策略")
    denied = client.post(
        "/api/v1/guardrails/simulate",
        json={"text": "hello", "direction": "input"},
        headers=headers,
    )
    assert denied.status_code == 403, denied.text
    allowed = client.post(
        "/api/v1/guardrails/simulate",
        json={"text": "hello", "direction": "input"},
    )
    assert allowed.status_code == 200, allowed.text
