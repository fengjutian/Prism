"""独立进程（L2）的回调闭环与签名客户端。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from prism_gateway import ChannelManager
from prism_gateway.server.app import create_app
from prism_gateway.server.backend import BackendClient
from prism_gateway.server.config import ServerSettings

DING_SECRET = "ding-app-secret"
CHANNEL_ID = "c1"


def _headers(secret: str = DING_SECRET) -> dict[str, str]:
    ts = str(int(time.time() * 1000))
    digest = hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256).digest()
    return {"timestamp": ts, "sign": base64.b64encode(digest).decode()}


def _payload(**overrides) -> dict:
    payload = {
        "msgtype": "text",
        "msgId": "msg-1",
        "text": {"content": "你好"},
        "senderStaffId": "staff-1",
        "conversationId": "cid-1",
        "conversationType": "1",
        "sessionWebhook": "https://oapi.dingtalk.com/robot/sendBySession?session=abc",
    }
    payload.update(overrides)
    return payload


class FakeBackend:
    def __init__(self, *, duplicate: bool = False) -> None:
        self.duplicate = duplicate
        self.posted: list[dict] = []
        self.events: list[dict] = []
        self.closed = False

    async def channel(self, channel_id: str) -> dict:
        return {
            "id": channel_id,
            "kind": "dingtalk",
            "name": "钉钉",
            "agent_id": "agent-1",
            "config": {"client_id": "ding-app", "client_secret": DING_SECRET},
        }

    async def post_message(self, channel_id: str, payload: dict) -> dict:
        self.posted.append(payload)
        if self.duplicate:
            return {"duplicate": True}
        return {"reply": "收到", "conversation_id": "conv-1", "run_id": "run-1"}

    async def event(self, channel_id: str, event_id: str, payload: dict) -> dict:
        self.events.append({"channel_id": channel_id, "event_id": event_id, **payload})
        return {"ok": True}

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def sent(monkeypatch):
    calls: list[dict] = []

    async def fake_send_text(url: str, payload: dict, *, params=None, headers=None, operation="发送回复"):
        calls.append({"url": url, "payload": payload})

    monkeypatch.setattr("prism_gateway.channels.dingtalk.transports.send_text", fake_send_text)
    return calls


def _client(backend: FakeBackend, manager: ChannelManager | None = None) -> TestClient:
    app = create_app(
        ServerSettings(service_key="service-key"),
        backend=backend,
        manager=manager or ChannelManager(),
    )
    return TestClient(app)


def test_webhook_runs_backend_and_delivers_reply(sent):
    backend = FakeBackend()
    with _client(backend) as client:
        response = client.post(
            f"/channels/{CHANNEL_ID}/webhook",
            json=_payload(),
            headers=_headers(),
        )
        assert response.status_code == 200, response.text

    assert backend.posted[0]["text"] == "你好"
    assert backend.posted[0]["external_user_id"] == "staff-1"
    assert sent and sent[0]["payload"]["text"]["content"] == "收到"
    assert backend.events[-1]["status"] == "succeeded"
    assert backend.events[-1]["conversation_id"] == "conv-1"


def test_duplicate_message_does_not_send_again(sent):
    backend = FakeBackend(duplicate=True)
    with _client(backend) as client:
        response = client.post(
            f"/channels/{CHANNEL_ID}/webhook",
            json=_payload(),
            headers=_headers(),
        )
        assert response.status_code == 200, response.text

    assert backend.posted
    assert sent == []
    assert backend.events[-1]["status"] == "succeeded"


def test_busy_channel_returns_503(sent):
    backend = FakeBackend()
    manager = ChannelManager(max_inflight=1)
    admission = manager.admission(CHANNEL_ID)
    try:
        with _client(backend, manager) as client:
            response = client.post(
                f"/channels/{CHANNEL_ID}/webhook",
                json=_payload(),
                headers=_headers(),
            )
            assert response.status_code == 503
            assert response.headers["Retry-After"] == "1"
    finally:
        admission.release()
    assert sent == []


def test_bad_platform_signature_is_rejected(sent):
    backend = FakeBackend()
    with _client(backend) as client:
        response = client.post(
            f"/channels/{CHANNEL_ID}/webhook",
            json=_payload(),
            headers=_headers("wrong-secret"),
        )
    assert response.status_code == 401
    assert backend.posted == []
    assert sent == []


def test_backend_client_signs_body_with_service_key():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "c1"})

    async def scenario():
        client = BackendClient(
            "http://backend:8000",
            "service-key",
            transport=httpx.MockTransport(handler),
        )
        try:
            await client.channel("c1")
        finally:
            await client.aclose()

    asyncio.run(scenario())
    assert len(seen) == 1
    request = seen[0]
    timestamp = request.headers["x-gateway-timestamp"]
    canonical = (
        f"{request.method}\n{request.url.path}\n{timestamp}\n".encode()
        + request.content
    )
    expected = hmac.new(b"service-key", canonical, hashlib.sha256).hexdigest()
    assert request.headers["x-gateway-signature"] == expected
    assert request.url.path == "/api/v1/internal/channels/c1"


def test_server_rejects_missing_channel():
    backend = FakeBackend()

    async def missing(channel_id: str) -> dict:
        from prism_gateway.server.backend import BackendError

        raise BackendError(404, "not found")

    backend.channel = missing  # type: ignore[method-assign]
    with _client(backend) as client:
        response = client.post(
            f"/channels/{CHANNEL_ID}/webhook",
            content=json.dumps(_payload()),
            headers=_headers(),
        )
    assert response.status_code == 404
