"""L2 内部接口：服务签名、配置下发、消息执行与状态回写。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import pytest
from prism_gateway import transports as delivery

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ChannelEvent

SECRETS_KEY = base64.b64encode(b"c" * 32).decode()
DING_SECRET = "ding-app-secret"
SERVICE_KEY = "gateway-service-key"


@pytest.fixture(autouse=True)
def gateway_env(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", SECRETS_KEY, raising=False)
    monkeypatch.setattr(settings, "channel_gateway_service_key", SERVICE_KEY, raising=False)
    monkeypatch.setattr(settings, "channel_rate_limit_per_minute", 0, raising=False)
    delivery.clear_token_cache()
    yield
    delivery.clear_token_cache()


@pytest.fixture
def channel(client, agent):
    response = client.post(
        f"/api/v1/agents/{agent['id']}/channels",
        json={
            "kind": "dingtalk",
            "name": "钉钉机器人",
            "config": {"client_id": "ding-app", "client_secret": DING_SECRET},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _signed(
    body: bytes = b"",
    *,
    method: str = "GET",
    path: str = "",
    key: str = SERVICE_KEY,
    timestamp: str | None = None,
) -> dict[str, str]:
    ts = timestamp or str(int(time.time()))
    canonical = f"{method}\n{path}\n{ts}\n".encode() + body
    signature = hmac.new(key.encode(), canonical, hashlib.sha256).hexdigest()
    return {"X-Gateway-Timestamp": ts, "X-Gateway-Signature": signature}


def test_internal_config_requires_service_key(client, channel, monkeypatch):
    monkeypatch.setattr(settings, "channel_gateway_service_key", "", raising=False)
    monkeypatch.setattr(settings, "channel_gateway_service_key_previous", "", raising=False)
    path = f"/api/v1/internal/channels/{channel['id']}"
    response = client.get(path, headers=_signed(path=path))
    assert response.status_code == 404


def test_internal_config_rejects_bad_signature(client, channel):
    path = f"/api/v1/internal/channels/{channel['id']}"
    response = client.get(path, headers=_signed(path=path, key="wrong-key"))
    assert response.status_code == 401


def test_internal_config_rejects_stale_signature(client, channel):
    path = f"/api/v1/internal/channels/{channel['id']}"
    stale = str(int(time.time()) - 3600)
    response = client.get(path, headers=_signed(path=path, timestamp=stale))
    assert response.status_code == 401


def test_internal_signature_binds_method_and_path(client, channel):
    path = f"/api/v1/internal/channels/{channel['id']}"
    # 用“只签 timestamp + body”的旧口径签名，必须被拒绝。
    ts = str(int(time.time()))
    legacy = hmac.new(SERVICE_KEY.encode(), ts.encode() + b"\n", hashlib.sha256).hexdigest()
    response = client.get(
        path,
        headers={"X-Gateway-Timestamp": ts, "X-Gateway-Signature": legacy},
    )
    assert response.status_code == 401

    # 为 GET 配置签的请求，不能换到 POST 消息路径上重放。
    headers = _signed(method="GET", path=path)
    body = b'{"event_id":"evt-x","external_user_id":"staff-1","text":"hi"}'
    replay = client.post(
        f"/api/v1/internal/channels/{channel['id']}/messages",
        content=body,
        headers={**headers, "content-type": "application/json"},
    )
    assert replay.status_code == 401


def test_internal_config_returns_decrypted_channel(client, channel):
    path = f"/api/v1/internal/channels/{channel['id']}"
    response = client.get(path, headers=_signed(path=path))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload["kind"] == "dingtalk"
    assert payload["config"]["client_secret"] == DING_SECRET


def test_internal_config_accepts_previous_key_during_rotation(client, channel, monkeypatch):
    path = f"/api/v1/internal/channels/{channel['id']}"
    monkeypatch.setattr(settings, "channel_gateway_service_key", "new-key", raising=False)
    monkeypatch.setattr(settings, "channel_gateway_service_key_previous", SERVICE_KEY, raising=False)
    response = client.get(path, headers=_signed(path=path))
    assert response.status_code == 200, response.text


def test_internal_message_runs_agent_and_is_idempotent(client, channel):
    path = f"/api/v1/internal/channels/{channel['id']}/messages"
    body = (
        b'{"event_id":"evt-1","external_user_id":"staff-1","text":"\xe4\xbd\xa0\xe5\xa5\xbd"}'
    )
    headers = {**_signed(body, method="POST", path=path), "content-type": "application/json"}
    response = client.post(path, content=body, headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["duplicate"] is False
    assert payload["reply"]
    assert payload["conversation_id"]
    assert payload["run_id"]

    duplicate = client.post(path, content=body, headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True


def test_internal_rejects_oversized_body(client, channel, monkeypatch):
    monkeypatch.setattr(settings, "channel_gateway_internal_max_bytes", 8, raising=False)
    path = f"/api/v1/internal/channels/{channel['id']}/messages"
    body = b'{"event_id":"evt-big","external_user_id":"staff-1","text":"hi"}'
    response = client.post(
        path,
        content=body,
        headers={**_signed(body, method="POST", path=path), "content-type": "application/json"},
    )
    assert response.status_code == 413


def test_internal_message_accepts_images_and_passes_urls(client, channel, monkeypatch):
    from app.api.v1.integrations import internal_gateway

    monkeypatch.setattr(settings, "channel_media_enabled", True, raising=False)
    seen: dict[str, tuple[str, ...]] = {}

    async def fake_handle(db, **kwargs):  # noqa: ARG001
        seen["images"] = kwargs["image_urls"]
        return SimpleNamespace(id="conv-1"), "run-1", "看到了"

    monkeypatch.setattr(internal_gateway, "handle_inbound", fake_handle)
    path = f"/api/v1/internal/channels/{channel['id']}/messages"
    body = json.dumps(
        {
            "event_id": "evt-img",
            "external_user_id": "staff-1",
            "text": "",
            "images": [{"media_type": "image/png", "data_base64": "aGVsbG8="}],
        }
    ).encode()
    response = client.post(
        path,
        content=body,
        headers={**_signed(body, method="POST", path=path), "content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "看到了"
    assert seen["images"] == ("data:image/png;base64,aGVsbG8=",)


def test_internal_group_message_without_mention_is_ignored(client, channel):
    body = json.dumps(
        {
            "event_id": "evt-group-1",
            "external_user_id": "staff-1",
            "text": "随便聊聊",
            "is_group": True,
            "mentioned": False,
        },
        ensure_ascii=False,
    ).encode()
    response = client.post(
        f"/api/v1/internal/channels/{channel['id']}/messages",
        content=body,
        headers={
            **_signed(body, method="POST", path=f"/api/v1/internal/channels/{channel['id']}/messages"),
            "content-type": "application/json",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["ignored"] is True
    assert response.json()["reply"] == ""


def test_internal_event_updates_status(client, channel):
    path = f"/api/v1/internal/channels/{channel['id']}/messages"
    body = b'{"event_id":"evt-2","external_user_id":"staff-1","text":"hi"}'
    created = client.post(
        path,
        content=body,
        headers={**_signed(body, method="POST", path=path), "content-type": "application/json"},
    )
    assert created.status_code == 200, created.text

    event_path = f"/api/v1/internal/channels/{channel['id']}/events/evt-2"
    event_body = b'{"status":"succeeded","conversation_id":"conv-1","run_id":"run-1"}'
    response = client.post(
        event_path,
        content=event_body,
        headers={
            **_signed(event_body, method="POST", path=event_path),
            "content-type": "application/json",
        },
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        event = db.query(ChannelEvent).filter(ChannelEvent.event_id == "evt-2").one()
        assert event.status == "succeeded"
        assert event.conversation_id == "conv-1"
        assert event.run_id == "run-1"
