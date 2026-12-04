"""通用 webhook 通道：入站消息 → 会话绑定 → 回复。"""

import pytest

from app.db.session import SessionLocal
from app.models.entities import ChannelLink


def _send(client, agent_id: str, text: str, user: str = "u-1", **extra):
    return client.post(
        "/api/v1/channels/webhook/messages",
        json={"agent_id": agent_id, "text": text, "external_user_id": user, **extra},
    )


def test_first_message_creates_conversation(client, agent):
    response = _send(client, agent["id"], "你好")
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["reply"]
    assert body["conversation_id"]
    assert body["run_id"].startswith("run_")

    with SessionLocal() as db:
        links = db.query(ChannelLink).filter(ChannelLink.agent_id == agent["id"]).all()
        assert len(links) == 1
        assert links[0].external_user_id == "u-1"
        assert links[0].channel == "webhook"
        assert links[0].conversation_id == body["conversation_id"]


def test_same_user_reuses_conversation(client, agent):
    first = _send(client, agent["id"], "第一句").json()
    second = _send(client, agent["id"], "第二句").json()

    assert second["conversation_id"] == first["conversation_id"]

    messages = client.get(f"/api/v1/conversations/{first['conversation_id']}/messages").json()
    assert messages["total"] == 4  # 两轮，每轮 user + assistant


def test_different_users_get_different_conversations(client, agent):
    a = _send(client, agent["id"], "我是甲", user="u-a").json()
    b = _send(client, agent["id"], "我是乙", user="u-b").json()

    assert a["conversation_id"] != b["conversation_id"]


def test_same_user_different_agents_are_isolated(client, agent):
    other = client.post("/api/v1/agents", json={"name": "另一个 Agent"}).json()

    a = _send(client, agent["id"], "在 A", user="u-1").json()
    b = _send(client, other["id"], "在 B", user="u-1").json()

    assert a["conversation_id"] != b["conversation_id"]


def test_explicit_conversation_id_skips_binding(client, agent):
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()

    body = _send(client, agent["id"], "直接指定会话", conversation_id=conversation["id"]).json()
    assert body["conversation_id"] == conversation["id"]

    with SessionLocal() as db:
        assert db.query(ChannelLink).count() == 0


def test_explicit_conversation_must_belong_to_agent(client, agent):
    other = client.post("/api/v1/agents", json={"name": "另一个"}).json()
    foreign = client.post(f"/api/v1/agents/{other['id']}/conversations", json={}).json()

    response = _send(client, agent["id"], "x", conversation_id=foreign["id"])
    assert response.status_code == 404


def test_unknown_agent_returns_404(client):
    assert _send(client, "missing", "x").status_code == 404


def test_empty_text_is_rejected(client, agent):
    assert _send(client, agent["id"], "").status_code == 422


def test_custom_channel_name(client, agent):
    body = _send(client, agent["id"], "来自钉钉", channel="dingtalk").json()
    with SessionLocal() as db:
        link = db.query(ChannelLink).first()
        assert link.channel == "dingtalk"
        assert link.conversation_id == body["conversation_id"]
    assert body["conversation_id"]


def test_channel_requires_write_permission(client, agent, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/channels/webhook/messages",
        json={"agent_id": agent["id"], "text": "x", "external_user_id": "u"},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_channel_is_tenant_scoped(client, agent, tenant_key):
    other = tenant_key("tenant-b")
    response = client.post(
        "/api/v1/channels/webhook/messages",
        json={"agent_id": agent["id"], "text": "x", "external_user_id": "u"},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


def test_channel_is_audited(client, agent):
    _send(client, agent["id"], "审计一下")
    logs = client.get("/api/v1/audit-logs", params={"action": "channel.inbound"}).json()
    assert logs["total"] == 1


def test_binding_disappears_with_agent(client, agent):
    _send(client, agent["id"], "第一句")
    client.delete(f"/api/v1/agents/{agent['id']}")

    # Agent 删了，绑定也随之失效（再发应当 404）
    assert _send(client, agent["id"], "还在吗").status_code == 404


@pytest.mark.parametrize("text", ["x" * 30001])
def test_oversized_text_is_rejected(client, agent, text):
    assert _send(client, agent["id"], text).status_code == 422
