"""Grounding rail 与工具入参 rail（Execution 层）。"""

from __future__ import annotations

import asyncio
import base64
import json
from types import SimpleNamespace

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Run
from app.services.agents.tools.run_tools import amoderated_tool_result_message
from app.services.governance import guardrails
from app.services.model_providers.model_gateway import ToolCall
from app.services.tooling.core.gateway import ToolCallOutcome, ToolGateway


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


def test_model_policy_supports_data_surfaces(client):
    created = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "知识模型审核",
            "direction": "knowledge",
            "action": "block",
            "kind": "model",
            "model": "guard-model",
            "config": {"prompt": "判断知识片段是否违规。"},
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["kind"] == "model"
    rejected = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "记忆写入模型审核",
            "direction": "mem_write",
            "action": "block",
            "kind": "model",
            "model": "guard-model",
            "config": {"prompt": "x"},
        },
    )
    assert rejected.status_code == 201, rejected.text


def test_model_rail_on_knowledge_surface(client, monkeypatch):
    _enable(monkeypatch)
    client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "知识模型审核",
            "direction": "knowledge",
            "action": "block",
            "kind": "model",
            "model": "guard-model",
            "config": {"prompt": "判断知识片段是否违规。"},
        },
    )

    async def fake(db, *, model, messages, tenant_id):
        return SimpleNamespace(text='{"block": true, "rule": "knowledge-unsafe"}')

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    with SessionLocal() as db:
        result = asyncio.run(guardrails.acheck_surface(db, "一段知识内容", "knowledge"))
    assert result.blocked is True
    assert any(hit.rule == "knowledge-unsafe" for hit in result.hits)


def test_model_rail_on_attachment_path(client, monkeypatch):
    _enable(monkeypatch)
    client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "附件模型审核",
            "direction": "attachment",
            "action": "block",
            "kind": "model",
            "model": "guard-model",
            "config": {"prompt": "判断附件文本是否违规。"},
        },
    )

    async def fake(db, *, model, messages, tenant_id):
        return SimpleNamespace(text='{"block": true, "rule": "attachment-unsafe"}')

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    agent = client.post("/api/v1/agents", json={"name": "附件模型 rail"}).json()
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={
            "content": "看附件",
            "attachments": [
                {
                    "filename": "note.txt",
                    "data_base64": base64.b64encode("机密附件正文".encode()).decode(),
                }
            ],
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "guardrail_blocked"
    events = client.get("/api/v1/guardrails/events?direction=attachment").json()["items"]
    assert events and events[0]["rule"] == "attachment-unsafe"


def test_model_rail_on_tool_result_path(client, monkeypatch):
    _enable(monkeypatch)
    client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "工具结果模型审核",
            "direction": "tool_result",
            "action": "block",
            "kind": "model",
            "model": "guard-model",
            "config": {"prompt": "判断工具结果是否违规。"},
        },
    )

    async def fake(db, *, model, messages, tenant_id):
        return SimpleNamespace(text='{"block": true, "rule": "tool-result-unsafe"}')

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    call = ToolCall(id="call-1", name="echo", arguments={"text": "x"})
    outcome = ToolCallOutcome(
        invocation_id="inv-1",
        tool_name="echo",
        status="succeeded",
        allowed=True,
        reason="ok",
        result={"text": "工具返回内容"},
    )
    with SessionLocal() as db:
        message = asyncio.run(amoderated_tool_result_message(db, call, outcome))
    payload = json.loads(message["content"])
    assert payload["status"] == "blocked"
    assert payload["error"]["code"] == "guardrail_blocked"


def test_model_rail_on_mem_write_path(client, monkeypatch):
    _enable(monkeypatch)
    client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "记忆写入模型审核",
            "direction": "mem_write",
            "action": "block",
            "kind": "model",
            "model": "guard-model",
            "config": {"prompt": "判断记忆写入是否违规。"},
        },
    )

    async def fake(db, *, model, messages, tenant_id):
        return SimpleNamespace(text='{"block": true, "rule": "mem-write-unsafe"}')

    monkeypatch.setattr(guardrails, "_invoke_guardrail_model", fake)
    response = client.post("/api/v1/memories", json={"content": "一段需要拦截的记忆"})
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "guardrail_blocked"
