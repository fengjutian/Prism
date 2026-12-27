"""Grounding rail 与工具入参 rail（Execution 层）。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Run
from app.services.governance import guardrails
from app.services.tooling.core.gateway import ToolGateway


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)


def _grounding_policy(client, **overrides) -> dict:
    payload = {
        "name": "证据校验",
        "direction": "output",
        "action": "block",
        "kind": "grounding",
        "model": "guard-model",
        "config": {"prompt": "只有当回答被证据支撑时才 block=false。"},
    }
    payload.update(overrides)
    response = client.post("/api/v1/guardrails/policies", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_grounding_policy_validation(client):
    assert (
        client.post(
            "/api/v1/guardrails/policies",
            json={
                "name": "错误作用面",
                "direction": "knowledge",
                "action": "block",
                "kind": "grounding",
                "config": {},
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/guardrails/policies",
            json={
                "name": "错误动作",
                "direction": "output",
                "action": "redact",
                "kind": "grounding",
                "config": {},
            },
        ).status_code
        == 422
    )
    created = _grounding_policy(client)
    assert created["kind"] == "grounding"
    assert created["model"] == "guard-model"


def test_grounding_rail_blocks_unsupported_claims(client, monkeypatch):
    _enable(monkeypatch)
    _grounding_policy(client)
    captured: dict = {}

    async def fake(db, *, model, messages, tenant_id):
        captured["model"] = model
        captured["messages"] = messages
        return SimpleNamespace(text='{"block": true, "rule": "证据不足以支撑"}')

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    with SessionLocal() as db:
        result = asyncio.run(
            guardrails.acheck(
                db,
                "系统将在明天完成交付。",
                "output",
                evidence={"K1": "当前仍在开发中，尚无交付日期。"},
                question="什么时候交付？",
            )
        )
    assert result.blocked is True
    assert any(hit.rule == "证据不足以支撑" for hit in result.hits)
    joined = json.dumps(captured["messages"], ensure_ascii=False)
    assert "当前仍在开发中" in joined and "什么时候交付" in joined
    assert captured["model"] == "guard-model"


def test_grounding_rail_without_evidence_skips_model(client, monkeypatch):
    _enable(monkeypatch)
    _grounding_policy(client)

    async def fake(db, *, model, messages, tenant_id):
        raise AssertionError("没有证据时不应调用模型")

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    with SessionLocal() as db:
        result = asyncio.run(guardrails.acheck(db, "普通回答", "output"))
    assert result.blocked is False
    assert result.action == "pass"


def test_grounding_missing_evidence_can_block(client, monkeypatch):
    _enable(monkeypatch)
    _grounding_policy(client, config={"on_missing_evidence": "block"})

    async def fake(db, *, model, messages, tenant_id):
        raise AssertionError("缺失证据策略不应调用模型")

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    with SessionLocal() as db:
        result = asyncio.run(guardrails.acheck(db, "没有证据的回答", "output"))
    assert result.blocked is True
    assert any(hit.rule == "missing_evidence" for hit in result.hits)


def test_grounding_missing_evidence_config_validated(client):
    response = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "错误缺失策略",
            "direction": "output",
            "action": "block",
            "kind": "grounding",
            "config": {"on_missing_evidence": "allow"},
        },
    )
    assert response.status_code == 422, response.text


def test_tool_arguments_surface_blocks_before_execution(client, monkeypatch, conversation, allow_echo):
    _enable(monkeypatch)
    created = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "工具参数注入",
            "direction": "tool_args",
            "action": "block",
            "rules": [{"name": "删除命令", "pattern": r"rm\s+-rf"}],
        },
    )
    assert created.status_code == 201, created.text
    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "hello"})
    run_id = response.json()["run_id"]
    with SessionLocal() as db:
        assert db.get(Run, run_id) is not None
        outcome = asyncio.run(
            ToolGateway(db).invoke(
                run_id=run_id,
                agent_id=conversation["agent_id"],
                conversation_id=conversation["id"],
                tool_name="echo",
                arguments={"text": "please run rm -rf /"},
                offered_tools=["echo"],
            )
        )
    assert outcome.status == "denied"
    events = client.get("/api/v1/guardrails/events?direction=tool_args").json()["items"]
    assert events and events[0]["action"] == "block"
