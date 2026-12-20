"""Guided bot creator endpoints (manual path without lark-oapi)."""

from __future__ import annotations

from app.services.channels import bot_creators


def test_bot_creator_lists_manual_feishu_provider(client, agent, monkeypatch):
    monkeypatch.setattr(bot_creators, "qr_available", lambda: False)
    response = client.get(f"/api/v1/agents/{agent['id']}/bot-creators")
    assert response.status_code == 200, response.text
    providers = response.json()
    assert providers[0]["platform"] == "feishu"
    assert providers[0]["manual_required"] is True
    assert providers[0]["setup_url"]


def test_bot_creator_manual_session_can_create_channel(client, agent, monkeypatch):
    monkeypatch.setattr(bot_creators, "qr_available", lambda: False)
    created = client.post(
        f"/api/v1/agents/{agent['id']}/bot-creators/sessions",
        json={"platform": "feishu"},
    )
    assert created.status_code == 200, created.text
    session = created.json()
    assert session["status"] == "manual_required"
    assert session["app_id"] == ""

    completed = client.post(
        f"/api/v1/agents/{agent['id']}/bot-creators/sessions/{session['id']}/complete",
        json={
            "name": "手动飞书机器人",
            "app_id": "cli_manual",
            "app_secret": "secret-manual",
            "encrypt_key": "encrypt-manual",
            "verification_token": "verify-manual",
        },
    )
    assert completed.status_code == 200, completed.text
    channel = completed.json()
    assert channel["kind"] == "feishu"
    assert channel["name"] == "手动飞书机器人"
    assert channel["config"]["app_id"] == "cli_manual"

    status = client.get(
        f"/api/v1/agents/{agent['id']}/bot-creators/sessions/{session['id']}"
    )
    assert status.status_code == 200
    assert status.json()["status"] == "completed"
    assert status.json()["channel_id"] == channel["id"]


def test_bot_creator_completion_requires_credentials(client, agent, monkeypatch):
    monkeypatch.setattr(bot_creators, "qr_available", lambda: False)
    session = client.post(
        f"/api/v1/agents/{agent['id']}/bot-creators/sessions",
        json={"platform": "feishu"},
    ).json()
    response = client.post(
        f"/api/v1/agents/{agent['id']}/bot-creators/sessions/{session['id']}/complete",
        json={"name": "无凭据机器人"},
    )
    assert response.status_code == 422
