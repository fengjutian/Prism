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


def test_qr_session_calls_real_lark_register_app_without_unsupported_args(monkeypatch):
    import sys
    import types

    calls: dict[str, object] = {}
    fake = types.ModuleType("lark_oapi")

    def register_app(**kwargs):
        calls.update(kwargs)
        kwargs["on_qr_code"]({"url": "https://accounts.feishu.cn/qr/abc", "expire_in": 120})
        kwargs["on_status_change"]({"status": "polling"})
        return {"client_id": "cli_qr", "client_secret": "secret_qr"}

    fake.register_app = register_app
    monkeypatch.setitem(sys.modules, "lark_oapi", fake)
    session = bot_creators.BotCreatorSession(
        id="s1",
        platform="feishu",
        status="starting",
        created_at=0,
        expires_at=9_999_999_999,
    )

    bot_creators._start_qr_session(session, "feishu")

    assert "create_only" not in calls
    assert calls["cancel_event"] is session.cancel_event
    assert session.status == "created"
    assert session.app_id == "cli_qr"
    assert session.qr_url == "https://accounts.feishu.cn/qr/abc"


def test_bot_creator_qr_endpoint_returns_png(client, agent, monkeypatch):
    monkeypatch.setattr(bot_creators, "qr_available", lambda: False)
    session = client.post(
        f"/api/v1/agents/{agent['id']}/bot-creators/sessions",
        json={"platform": "feishu"},
    ).json()
    with bot_creators._lock:
        bot_creators._sessions[session["id"]].qr_url = "https://accounts.feishu.cn/qr/abc"
    monkeypatch.setattr(bot_creators, "qr_png", lambda text: b"\x89PNG\r\n\x1a\nfake")

    response = client.get(
        f"/api/v1/agents/{agent['id']}/bot-creators/sessions/{session['id']}/qr"
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("image/png")
    assert response.content.startswith(b"\x89PNG")


def test_qr_png_renders_real_png():
    data = bot_creators.qr_png("https://accounts.feishu.cn/qr/abc")
    assert data.startswith(b"\x89PNG")
    assert len(data) > 100

