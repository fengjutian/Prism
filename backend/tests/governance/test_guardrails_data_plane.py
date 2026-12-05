"""数据面内容检查（FR-5）：工具结果 / 知识片段 / 附件。"""

from __future__ import annotations

import base64

import pytest

from app.core.config import settings
from app.services.governance import guardrails


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "guardrail_enabled", True)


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


def _conversation(client) -> dict:
    agent = client.post("/api/v1/agents", json={"name": "数据面 Agent"}).json()
    response = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={})
    assert response.status_code == 201, response.text
    return response.json()


def _attachment(text: str) -> dict:
    return {
        "filename": "note.txt",
        "data_base64": base64.b64encode(text.encode("utf-8")).decode("ascii"),
    }


def test_attachment_direction_is_supported(client):
    policy = _policy(client, direction="attachment", action="log", pattern="机密", name="附件")
    assert policy["direction"] == "attachment"


def test_attachment_block_prevents_send(client, monkeypatch):
    _enable(monkeypatch)
    conversation = _conversation(client)
    _policy(client, direction="attachment", action="block", pattern="机密", name="附件拦截")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "看附件", "attachments": [_attachment("这份机密材料不能外传")]},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "guardrail_blocked"

    events = client.get("/api/v1/guardrails/events").json()["items"]
    assert events and events[0]["direction"] == "attachment"
    assert "机密材料" not in str(events[0])


def test_attachment_redact_is_used(client, monkeypatch):
    _enable(monkeypatch)
    conversation = _conversation(client)
    _policy(client, direction="attachment", action="redact", pattern="机密", name="附件脱敏")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "看附件", "attachments": [_attachment("这份机密材料不能外传")]},
    )
    assert response.status_code == 200, response.text
    stored = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    text = "\n".join(item["content"] for item in stored["items"])
    assert "[REDACTED]" in text


def test_l3_escalates_log_to_redact(client, monkeypatch):
    """L3 数据上「只记录」等于不处理：必须升级成脱敏。"""
    _enable(monkeypatch)
    _policy(client, direction="knowledge", action="log", pattern="机密", name="知识只记录")

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        result = guardrails.check_surface(db, "这是一段机密内容", "knowledge", level="L3")
    assert result.action == "redact"
    assert "[REDACTED]" in result.text
    assert "机密内容" not in result.text


def test_l2_keeps_log_action(client, monkeypatch):
    _enable(monkeypatch)
    _policy(client, direction="knowledge", action="log", pattern="机密", name="知识只记录")

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        result = guardrails.check_surface(db, "这是一段机密内容", "knowledge", level="L2")
    assert result.action == "log"
    assert result.text == "这是一段机密内容"


def test_l4_fails_closed_on_engine_error(client, monkeypatch):
    """L4 数据在规则引擎坏掉时不能按 fail-open 放行。"""
    _enable(monkeypatch)
    monkeypatch.setattr(settings, "guardrail_fail_open", True)
    _policy(client, direction="tool_result", action="redact", pattern="x", name="工具结果")

    def broken(pattern: str, flags: str):
        raise RuntimeError("boom")

    monkeypatch.setattr(guardrails, "_compile", broken)

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        l4 = guardrails.check_surface(db, "任意内容", "tool_result", level="L4")
        l2 = guardrails.check_surface(db, "任意内容", "tool_result", level="L2")
    assert l4.blocked is True
    assert l2.blocked is False


def test_unknown_surface_is_rejected():
    with pytest.raises(ValueError):
        guardrails.check_surface(None, "text", "input")  # type: ignore[arg-type]
