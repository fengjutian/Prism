"""渠道侧的斜杠命令：服务端命令就地执行，客户端命令明确拒绝。

这里钉住三件事：

1. 命令**不跑模型**——没有 Run 记录，也不消耗 token；
2. 命令在通道里仍然留痕（`slash.execute`，actor 是渠道）；
3. 客户端命令与写命令（`/compact`）在通道里**明确拒**，不被悄悄当成普通消息。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

import pytest
from prism_gateway import transports as delivery

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ChannelEvent, ChannelLink, Run

SECRETS_KEY = base64.b64encode(b"c" * 32).decode()
DING_SECRET = "ding-app-secret"


@pytest.fixture(autouse=True)
def channel_crypto(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", SECRETS_KEY, raising=False)
    monkeypatch.setattr(settings, "channel_rate_limit_per_minute", 0, raising=False)
    delivery.clear_token_cache()
    yield
    delivery.clear_token_cache()


@pytest.fixture
def sent(monkeypatch):
    """记录出站请求；token 接口返回固定 token，其余返回成功。"""
    calls: list[dict] = []

    async def fake_request(
        method: str,
        url: str,
        *,
        params=None,
        json_body=None,
        headers=None,
    ):
        calls.append(
            {
                "method": method,
                "url": url,
                "params": params or {},
                "json": json_body or {},
                "headers": headers or {},
            }
        )
        if url.endswith("/oauth2/accessToken"):
            return {"accessToken": "ding-token", "expireIn": 7200}
        return {"errcode": 0, "errmsg": "ok"}

    monkeypatch.setattr(delivery, "_request_json", fake_request)
    return calls


def _create_channel(client, agent_id: str):
    response = client.post(
        f"/api/v1/agents/{agent_id}/channels",
        json={
            "kind": "dingtalk",
            "name": "钉钉机器人",
            "config": {"client_id": "ding-app", "client_secret": DING_SECRET},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _dingtalk_headers(secret: str = DING_SECRET, timestamp: str | None = None):
    ts = timestamp or str(int(time.time() * 1000))
    digest = hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256).digest()
    return {"timestamp": ts, "sign": base64.b64encode(digest).decode()}


def _post_dingtalk(client, channel_id: str, text: str, msg_id: str = "msg-1"):
    payload = {
        "msgtype": "text",
        "msgId": msg_id,
        "text": {"content": text},
        "senderStaffId": "staff-1",
        "conversationId": "cid-1",
        "conversationType": "1",
        "sessionWebhook": "https://oapi.dingtalk.com/robot/sendBySession?session=abc",
    }
    return client.post(
        f"/api/v1/channels/{channel_id}/webhook",
        json=payload,
        headers=_dingtalk_headers(),
    )


def _send_webhook(client, agent_id: str, text: str, user: str = "u-1"):
    return client.post(
        "/api/v1/channels/webhook/messages",
        json={"agent_id": agent_id, "text": text, "external_user_id": user},
    )


# ---------------------------------------------------------------------------
# 服务端命令：就地执行，不跑模型
# ---------------------------------------------------------------------------


def test_status_command_does_not_run_the_model(client, agent, sent):
    channel = _create_channel(client, agent["id"])
    response = _post_dingtalk(client, channel["id"], "/status")
    assert response.status_code == 200, response.text

    # 回复推给平台用户的是命令正文，而不是模型的回答。
    assert len(sent) == 1
    content = sent[0]["json"]["text"]["content"]
    assert "会话：" in content
    assert "消息条数" in content

    with SessionLocal() as db:
        # 没有 Run：命令没进模型，也就没有 token 消耗。
        assert db.query(Run).count() == 0
        link = db.query(ChannelLink).one()
        assert link.channel == f"dingtalk:{channel['id'][:16]}"


def test_status_command_reuses_the_bound_conversation(client, agent, sent):
    channel = _create_channel(client, agent["id"])
    _post_dingtalk(client, channel["id"], "/status")
    _post_dingtalk(client, channel["id"], "/status", msg_id="msg-2")

    with SessionLocal() as db:
        # 两次命令落在同一个会话上（会话是按 ChannelLink 隐式绑定的）。
        assert db.query(ChannelLink).count() == 1


def test_memory_command_is_executed_in_the_channel(client, agent, sent):
    channel = _create_channel(client, agent["id"])
    _post_dingtalk(client, channel["id"], "/memory")

    assert len(sent) == 1
    content = sent[0]["json"]["text"]["content"]
    assert "长期记忆" in content

    with SessionLocal() as db:
        assert db.query(Run).count() == 0


def test_command_is_audited_with_the_channel_actor(client, agent, sent):
    channel = _create_channel(client, agent["id"])
    _post_dingtalk(client, channel["id"], "/status")

    logs = client.get("/api/v1/audit-logs", params={"action": "slash.execute"}).json()
    assert logs["total"] == 1
    entry = logs["items"][0]
    assert entry["actor"] == f"channel:{channel['id']}"
    assert entry["resource"] == "slash:status"


def test_duplicate_command_is_answered_once(client, agent, sent):
    """平台重试走 `ChannelEvent` 唯一约束：同一条消息只回一次。"""
    channel = _create_channel(client, agent["id"])
    assert _post_dingtalk(client, channel["id"], "/status").status_code == 200
    assert _post_dingtalk(client, channel["id"], "/status").status_code == 200

    assert len(sent) == 1
    with SessionLocal() as db:
        assert db.query(ChannelEvent).count() == 1
        assert db.query(Run).count() == 0


# ---------------------------------------------------------------------------
# 客户端命令与写命令：明确拒，不跑模型
# ---------------------------------------------------------------------------


def test_client_command_is_refused_in_the_channel(client, agent, sent):
    channel = _create_channel(client, agent["id"])
    _post_dingtalk(client, channel["id"], "/new")

    assert len(sent) == 1
    content = sent[0]["json"]["text"]["content"]
    assert "只能在 Web 界面使用" in content

    with SessionLocal() as db:
        assert db.query(Run).count() == 0


def test_write_command_is_refused_in_the_channel(client, agent, sent):
    """`/compact` 会调模型、消耗配额，通道里没有权限上下文，直接拒。"""
    channel = _create_channel(client, agent["id"])
    _post_dingtalk(client, channel["id"], "/compact")

    assert len(sent) == 1
    content = sent[0]["json"]["text"]["content"]
    assert "请在 Web 界面使用" in content

    with SessionLocal() as db:
        assert db.query(Run).count() == 0


def test_unknown_command_is_treated_as_a_normal_message(client, agent, sent):
    """不认识的斜杠文本照常发给模型——命令不能吃掉用户的输入。"""
    channel = _create_channel(client, agent["id"])
    _post_dingtalk(client, channel["id"], "/nope")

    assert len(sent) == 1
    with SessionLocal() as db:
        assert db.query(Run).count() == 1


# ---------------------------------------------------------------------------
# 通用 webhook（没有幂等键的那条路径）
# ---------------------------------------------------------------------------


def test_generic_webhook_runs_the_server_command(client, agent):
    response = _send_webhook(client, agent["id"], "/status")
    assert response.status_code == 200, response.text

    body = response.json()
    assert "会话：" in body["reply"]
    # 没有运行：命令不调模型。
    assert body["run_id"] == ""

    with SessionLocal() as db:
        assert db.query(Run).count() == 0
        assert db.query(ChannelLink).count() == 1


def test_generic_webhook_refuses_client_commands(client, agent):
    body = _send_webhook(client, agent["id"], "/new").json()
    assert "只能在 Web 界面使用" in body["reply"]
    assert body["run_id"] == ""


def test_generic_webhook_keeps_normal_messages_working(client, agent):
    body = _send_webhook(client, agent["id"], "你好").json()
    assert body["reply"]
    assert body["run_id"].startswith("run_")
