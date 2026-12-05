"""Prompt 防火墙：输入拦截/脱敏、输出拦截、事件不存原文。"""

from __future__ import annotations

import hashlib

from app.core.config import settings


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)


def _agent(client) -> dict:
    response = client.post("/api/v1/agents", json={"name": "审核 Agent"})
    assert response.status_code == 201, response.text
    return response.json()


def _conversation(client, agent_id: str) -> dict:
    response = client.post(f"/api/v1/agents/{agent_id}/conversations", json={})
    assert response.status_code == 201, response.text
    return response.json()


def _policy(client, *, direction: str, action: str, pattern: str, name: str = "p") -> dict:
    response = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": name,
            "direction": direction,
            "action": action,
            "rules": [{"name": "测试规则", "pattern": pattern}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_policy_crud_validates_regex(client):
    bad = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": "坏正则",
            "direction": "input",
            "action": "block",
            "rules": [{"name": "x", "pattern": "(["}],
        },
    )
    assert bad.status_code == 422, bad.text
    assert bad.json()["error"]["code"] == "validation_error"


def test_input_block_prevents_model_call(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    _policy(client, direction="input", action="block", pattern=r"1[3-9]\d{9}", name="手机号")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "我的手机是 13800138000"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "guardrail_blocked"

    messages = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    assert messages["total"] == 0

    events = client.get("/api/v1/guardrails/events").json()["items"]
    assert events and events[0]["direction"] == "input"
    assert events[0]["action"] == "block"
    # 只存哈希与长度，不存原文
    assert "13800138000" not in str(events[0])


def test_input_redact_is_persisted(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    _policy(client, direction="input", action="redact", pattern=r"1[3-9]\d{9}", name="手机号脱敏")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "我的手机是 13800138000"},
    )
    assert response.status_code == 200, response.text
    stored = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    assert "[REDACTED]" in stored["items"][0]["content"]
    assert "13800138000" not in stored["items"][0]["content"]


def test_output_block_returns_stable_code(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    _policy(client, direction="output", action="block", pattern=r"Mock Agent", name="输出拦截")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "guardrail_blocked"
    events = client.get("/api/v1/guardrails/events?direction=output").json()["items"]
    assert events and events[0]["action"] == "block"


def test_output_block_streams_no_delta(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    _policy(client, direction="output", action="block", pattern=r"Mock Agent", name="输出拦截")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": "你好"},
    )
    assert response.status_code == 200
    assert "guardrail_blocked" in response.text
    assert "event: delta" not in response.text


def test_event_hash_matches_content(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    _policy(client, direction="input", action="log", pattern=r"机密", name="日志")

    content = "这是机密内容"
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": content},
    )
    event = client.get("/api/v1/guardrails/events").json()["items"][0]
    assert event["content_chars"] == len(content)
    assert event["content_sha256"] == hashlib.sha256(content.encode()).hexdigest()


def test_policy_can_be_disabled(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    policy = _policy(client, direction="input", action="block", pattern=r"1[3-9]\d{9}")

    client.patch(f"/api/v1/guardrails/policies/{policy['id']}", json={"enabled": False})
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "13800138000"},
    )
    assert response.status_code == 200, response.text
