"""主动关怀 P0：决策、抑制、复核、撤销、反馈与租户隔离。"""

from __future__ import annotations

from app.db.session import SessionLocal
from app.models.entities import Channel
from app.services.proactive import service


def _channel(agent_id: str) -> str:
    with SessionLocal() as db:
        row = Channel(agent_id=agent_id, kind="dingtalk", name="proactive", config_json="{}", enabled=True)
        db.add(row)
        db.commit()
        return row.id


def _policy(client, agent_id: str, channel_id: str, **overrides):
    payload = {
        "agent_id": agent_id,
        "channel_id": channel_id,
        "name": "流失风险关怀",
        "event_type": "customer.risk",
        "external_user_id": "user-1",
        "message_template": "你好，看到你的风险等级为 {risk}，需要帮助吗？",
        "conditions": {"risk": "high"},
        "delivery_mode": "review",
        "quiet_start": "00:00",
        "quiet_end": "00:00",
        "min_interval_minutes": 60,
        "daily_limit": 2,
        "enabled": True,
    }
    payload.update(overrides)
    response = client.post("/api/v1/proactive/policies", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _event(client, key: str, *, risk: str = "high"):
    return client.post(
        "/api/v1/proactive/events/evaluate",
        json={
            "event_key": key,
            "event_type": "customer.risk",
            "subject_user_id": "user-1",
            "payload": {"risk": risk},
        },
    )


def test_event_creates_explainable_review_and_deduplicates(client, agent):
    policy = _policy(client, agent["id"], _channel(agent["id"]))

    response = _event(client, "risk-1")
    assert response.status_code == 201, response.text
    decision = response.json()["decisions"][0]
    assert decision["policy_id"] == policy["id"]
    assert decision["status"] == "pending"
    assert decision["explanation"] == "规则匹配，等待人工复核"
    assert "high" in decision["rendered_message"]

    duplicate = _event(client, "risk-1")
    assert duplicate.status_code == 201
    assert duplicate.json()["decisions"] == []


def test_frequency_suppression_cancel_and_feedback(client, agent):
    _policy(client, agent["id"], _channel(agent["id"]))
    first = _event(client, "risk-a").json()["decisions"][0]
    second = _event(client, "risk-b").json()["decisions"][0]
    assert second["status"] == "suppressed"
    assert "频率抑制" in second["explanation"]

    cancelled = client.post(f"/api/v1/proactive/decisions/{first['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    feedback = client.post(
        f"/api/v1/proactive/decisions/{first['id']}/feedback",
        json={"feedback": "too_frequent"},
    )
    assert feedback.status_code == 200
    assert feedback.json()["feedback"] == "too_frequent"


def test_conditions_and_quiet_hours_suppress_delivery(client, agent):
    channel_id = _channel(agent["id"])
    _policy(
        client,
        agent["id"],
        channel_id,
        quiet_start="00:00",
        quiet_end="23:59",
        min_interval_minutes=0,
    )
    unmatched = _event(client, "risk-low", risk="low")
    assert unmatched.json()["decisions"] == []

    matched = _event(client, "risk-high")
    decision = matched.json()["decisions"][0]
    assert decision["status"] == "suppressed"
    assert "静默时段" in decision["explanation"]


def test_policy_is_tenant_scoped(client, agent, tenant_key):
    _policy(client, agent["id"], _channel(agent["id"]))
    other_key = tenant_key("other")
    response = client.get(
        "/api/v1/proactive/policies",
        headers={"Authorization": f"Bearer {other_key}"},
    )
    assert response.status_code == 200
    assert response.json() == []


def test_auto_mode_delivers_only_after_explicit_opt_in(client, agent, monkeypatch):
    sent = []

    async def fake_push_message(db, **kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(service, "push_message", fake_push_message)
    _policy(
        client,
        agent["id"],
        _channel(agent["id"]),
        delivery_mode="auto",
        min_interval_minutes=0,
    )

    response = _event(client, "risk-auto")
    assert response.status_code == 201, response.text
    assert response.json()["decisions"][0]["status"] == "sent"
    assert sent[0]["external_user_id"] == "user-1"
