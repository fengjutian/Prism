"""飞书回调：URL 验证与群聊 @ 策略（L1）。"""

from __future__ import annotations

import base64
import json
import time

import pytest
from prism_gateway import transports
from prism_gateway.channels import feishu_crypto

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ChannelEvent

SECRETS_KEY = base64.b64encode(b"f" * 32).decode()
ENCRYPT_KEY = "feishu-encrypt-key"
VERIFY_TOKEN = "feishu-verify-token"


@pytest.fixture(autouse=True)
def feishu_env(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", SECRETS_KEY, raising=False)
    monkeypatch.setattr(settings, "channel_rate_limit_per_minute", 0, raising=False)
    transports.clear_token_cache()
    yield
    transports.clear_token_cache()


@pytest.fixture
def feishu(client, agent):
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels",
        json={
            "kind": "feishu",
            "name": "飞书机器人",
            "config": {
                "app_id": "cli_app",
                "app_secret": "app-secret",
                "encrypt_key": ENCRYPT_KEY,
                "verification_token": VERIFY_TOKEN,
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _body(payload: dict) -> bytes:
    plain = json.dumps(payload, ensure_ascii=False)
    cipher = feishu_crypto.encrypt(plain, ENCRYPT_KEY)
    return json.dumps({"encrypt": cipher}).encode()


def _headers(body: bytes) -> dict[str, str]:
    timestamp = str(int(time.time()))
    nonce = "nonce-1"
    return {
        "X-Lark-Request-Timestamp": timestamp,
        "X-Lark-Request-Nonce": nonce,
        "X-Lark-Signature": feishu_crypto.signature(ENCRYPT_KEY, timestamp, nonce, body),
    }


def _post(client, channel_id: str, payload: dict):
    body = _body(payload)
    return client.post(
        f"/api/v1/channels/{channel_id}/webhook",
        content=body,
        headers=_headers(body),
    )


def test_feishu_url_verification_returns_challenge(client, feishu):
    response = _post(
        client,
        feishu["id"],
        {"type": "url_verification", "challenge": "challenge-1", "token": VERIFY_TOKEN},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"challenge": "challenge-1"}


def test_feishu_group_without_mention_is_ignored(client, feishu):
    payload = {
        "schema": "2.0",
        "header": {"event_id": "evt-1", "event_type": "im.message.receive_v1", "token": VERIFY_TOKEN},
        "event": {
            "sender": {"sender_id": {"open_id": "ou_user"}},
            "message": {
                "message_id": "om_1",
                "chat_id": "oc_1",
                "chat_type": "group",
                "message_type": "text",
                "content": json.dumps({"text": "随便聊聊"}, ensure_ascii=False),
                "mentions": [],
            },
        },
    }
    response = _post(client, feishu["id"], payload)
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        assert db.query(ChannelEvent).count() == 0
