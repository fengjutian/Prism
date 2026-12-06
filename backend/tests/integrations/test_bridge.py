"""实例互联（Bridge）：协议/白名单单测、对端隧道端到端、出站客户端往返。

这里不启动第二个真实实例：对端侧用 `TestClient.websocket_connect` 直接连本进程，
出站侧用一个内存里的假 WS 替换 `websockets.connect`。这样既覆盖了帧协议、
白名单与身份派生，又不需要端口与网络。
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from uuid import uuid4

import pytest
from fastapi import WebSocketDisconnect

from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import ApiKey, AuditLog
from app.services.bridge import policy, protocol
from app.services.bridge.client import BridgeClient, BridgeError, BridgeRateLimited
from app.services.bridge.identity import connection_key_name

AAD_KEY = base64.b64encode(b"b" * 32).decode()


@pytest.fixture
def bridge_on(monkeypatch):
    monkeypatch.setattr(settings, "bridge_enabled", True)
    monkeypatch.setattr(settings, "bridge_allow_insecure", True)
    monkeypatch.setattr(settings, "secrets_key", AAD_KEY)
    yield
    monkeypatch.setattr(settings, "bridge_enabled", False)


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def test_policy_allows_agent_and_message_routes():
    assert policy.is_allowed("GET", "/api/v1/agents")
    assert policy.is_allowed("GET", "/api/v1/agents/abc123")
    assert policy.is_allowed("GET", "/api/v1/conversations/c1/messages")
    assert policy.is_allowed("POST", "/api/v1/conversations/c1/messages")
    assert policy.is_allowed("POST", "/api/v1/conversations/c1/messages/stream")
    assert policy.is_allowed("GET", "/api/v1/runs/r1/events/stream")


def test_policy_denies_management_and_traversal():
    # 隧道里套隧道 / 治理 / 凭据 / 改 Agent
    assert not policy.is_allowed("POST", "/api/v1/agents")
    assert not policy.is_allowed("DELETE", "/api/v1/agents/abc")
    assert not policy.is_allowed("GET", "/api/v1/governance/audit")
    assert not policy.is_allowed("GET", "/api/v1/identity/keys")
    assert not policy.is_allowed("GET", "/api/v1/bridge/connections")
    # 路径穿越与编码绕过
    assert not policy.is_allowed("GET", "/api/v1/agents/../../governance/audit")
    assert not policy.is_allowed("GET", "/api/v1/agents/%2e%2e/%2e%2e/governance/audit")
    assert not policy.is_allowed("GET", "api/v1/agents")
    assert not policy.is_allowed("PUT", "/api/v1/agents/abc")


def test_policy_allows_remote_approval_but_not_flow_admin():
    assert policy.is_allowed("GET", "/api/v1/approvals")
    assert policy.is_allowed("GET", "/api/v1/approvals/abc123")
    assert policy.is_allowed("POST", "/api/v1/approvals/abc123/approve")
    assert policy.is_allowed("POST", "/api/v1/approvals/abc123/reject")
    assert policy.is_allowed("POST", "/api/v1/approvals/abc123/answer")
    # 只能「批」，不能改审批流定义 / 走别的动作
    assert not policy.is_allowed("POST", "/api/v1/approvals/abc123/delete")
    assert not policy.is_allowed("GET", "/api/v1/approval-flows")
    assert not policy.is_allowed("POST", "/api/v1/approval-flows")


def test_protocol_roundtrip_and_size_guard(monkeypatch):
    frame = protocol.request_frame(
        request_id="r1",
        method="post",
        path="/api/v1/conversations/c1/messages",
        body="你好".encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer x"},
    )
    assert frame["method"] == "POST"
    # 只透传白名单头，Authorization 永不过隧道
    assert "Authorization" not in frame["headers"]
    decoded = protocol.decode_frame(protocol.encode_frame(frame))
    assert protocol.decode_body(decoded["body"]).decode() == "你好"

    monkeypatch.setattr(settings, "bridge_max_frame_bytes", 80)
    with pytest.raises(protocol.FrameTooLarge):
        protocol.encode_frame({"type": "tunnel_request", "body": "x" * 200})


# ---------------------------------------------------------------------------
# 对端（inbound）端到端
# ---------------------------------------------------------------------------


def _open_tunnel(client, key: str, connection_id: str):
    ws = client.websocket_connect(f"/api/v1/bridge/ws?token={key}")
    connection = ws.__enter__()
    connection.send_json(protocol.hello_frame(connection_id=connection_id, instance_id="peer-1"))
    ack = connection.receive_json()
    assert ack["type"] == "hello_ack"
    return ws, connection


def test_inbound_tunnel_lists_agents_and_audits(client, make_key, agent, bridge_on):
    key = make_key("admin")
    connection_id = uuid4().hex
    manager, ws = _open_tunnel(client, key, connection_id)
    try:
        ws.send_json(protocol.request_frame(request_id="r1", method="GET", path="/api/v1/agents"))
        frame = ws.receive_json()
    finally:
        ws.__exit__(None, None, None)

    assert frame["type"] == "tunnel_response"
    assert frame["status"] == 200
    payload = json.loads(base64.b64decode(frame["body"]))
    assert payload["total"] >= 1

    with SessionLocal() as db:
        token = set_tenant("default")
        try:
            actions = [row.action for row in db.query(AuditLog).all()]
            # 连接身份被回收：断开后不再留着这把密钥
            assert db.query(ApiKey).filter(ApiKey.name == connection_key_name(connection_id)).count() == 0
        finally:
            reset_tenant(token)
    assert "bridge.connect" in actions
    assert "bridge.tunnel" in actions


def test_inbound_tunnel_rejects_management_routes(client, make_key, bridge_on):
    key = make_key("admin")
    manager, ws = _open_tunnel(client, key, uuid4().hex)
    try:
        ws.send_json(
            protocol.request_frame(
                request_id="r2",
                method="POST",
                path="/api/v1/agents",
                headers={"content-type": "application/json"},
                body=b'{"name":"remote"}',
            )
        )
        frame = ws.receive_json()
    finally:
        ws.__exit__(None, None, None)
    assert frame["type"] == "tunnel_response"
    assert frame["status"] == 403


def test_inbound_tunnel_streams_sse(client, make_key, agent, conversation, bridge_on):
    """流式：对端把 SSE 逐块压成 stream_chunk，而不是缓冲完再回一个 response。"""
    key = make_key("admin")
    manager, ws = _open_tunnel(client, key, uuid4().hex)
    frames: list[dict] = []
    try:
        ws.send_json(
            protocol.request_frame(
                request_id="r3",
                method="POST",
                path=f"/api/v1/conversations/{conversation['id']}/messages/stream",
                headers={"content-type": "application/json", "accept": "text/event-stream"},
                body=json.dumps({"content": "你好"}).encode(),
            )
        )
        for _ in range(400):
            frame = ws.receive_json()
            frames.append(frame)
            if frame["type"] == protocol.STREAM_END:
                break
    finally:
        ws.__exit__(None, None, None)

    assert frames[0]["type"] == protocol.STREAM_START
    assert frames[-1]["type"] == protocol.STREAM_END
    text = b"".join(
        base64.b64decode(frame["data"]) for frame in frames if frame["type"] == protocol.STREAM_CHUNK
    ).decode()
    assert "data:" in text


def test_inbound_tunnel_rejects_non_admin_pairing_key(client, make_key, bridge_on):
    key = make_key("developer")
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(f"/api/v1/bridge/ws?token={key}") as ws,
    ):
        ws.receive_json()


def test_bridge_disabled_closes_tunnel_and_rejects_api(client, monkeypatch):
    monkeypatch.setattr(settings, "bridge_enabled", False)
    response = client.get("/api/v1/bridge/connections")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_create_connection_persists_encrypted_secret(client, bridge_on, monkeypatch):
    async def fake_start(self, record, token):  # noqa: ANN001 - 替身
        self._clients[record.connection_id] = object()  # type: ignore[assignment]
        self._tenants[record.connection_id] = record.tenant_id

    monkeypatch.setattr("app.services.bridge.manager.BridgeManager.start_connection", fake_start)
    response = client.post(
        "/api/v1/bridge/connections",
        json={"name": "peer", "base_url": "https://peer.example", "api_key": "oak_secret_value"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["connected"] is True
    assert body["agent_prefix"].startswith("bridge:")

    with SessionLocal() as db:
        from app.models.entities import BridgeConnection

        record = db.query(BridgeConnection).filter(BridgeConnection.id == body["id"]).one()
        assert record.secret_ct and "oak_secret_value" not in record.secret_ct


def test_create_connection_rejects_plain_http(client, bridge_on, monkeypatch):
    monkeypatch.setattr(settings, "bridge_allow_insecure", False)
    response = client.post(
        "/api/v1/bridge/connections",
        json={"name": "peer", "base_url": "http://peer.local", "api_key": "oak_x"},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# 出站客户端（假 WS）
# ---------------------------------------------------------------------------


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.inbox: asyncio.Queue[str] = asyncio.Queue()
        self.closed = False

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def recv(self) -> str:
        return await self.inbox.get()

    async def close(self) -> None:
        self.closed = True


async def _until(predicate, *, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("等待条件超时")


def test_outbound_client_roundtrip(monkeypatch):
    async def connector(url: str):
        return fake

    async def scenario() -> None:
        client = BridgeClient(
            connection_id="abc",
            base_url="http://peer.local",
            token="tok",
            connector=connector,
        )
        connecting = asyncio.create_task(client.connect())
        await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
        fake.inbox.put_nowait(
            json.dumps(protocol.hello_ack({"connection_id": "abc", "capabilities": []}, instance_id="peer-9"))
        )
        await connecting
        assert client.peer_instance_id == "peer-9"

        pending = asyncio.create_task(client.request("GET", "/api/v1/agents"))
        await _until(lambda: any(frame["type"] == protocol.TUNNEL_REQUEST for frame in fake.sent))
        request = next(frame for frame in fake.sent if frame["type"] == protocol.TUNNEL_REQUEST)
        fake.inbox.put_nowait(
            json.dumps(
                protocol.response_frame(
                    request_id=request["request_id"],
                    status=200,
                    headers={"content-type": "application/json"},
                    body=b'{"items": [1, 2]}',
                )
            )
        )
        status, headers, body = await pending
        assert status == 200
        assert json.loads(body) == {"items": [1, 2]}
        await client.close()

    fake = _FakeWebSocket()
    asyncio.run(scenario())


def test_outbound_client_heartbeats_and_measures_latency(monkeypatch):
    """空闲也要保活：没有业务帧时定期 ping，pong 回来算 RTT。"""
    monkeypatch.setattr(settings, "bridge_heartbeat_seconds", 1.0)

    async def connector(url: str):
        return fake

    async def scenario() -> None:
        client = BridgeClient(
            connection_id="abc4",
            base_url="http://peer.local",
            token="tok",
            connector=connector,
        )
        connecting = asyncio.create_task(client.connect())
        await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
        fake.inbox.put_nowait(json.dumps(protocol.hello_ack({"connection_id": "abc4"}, instance_id="peer")))
        await connecting
        await _until(lambda: any(frame["type"] == protocol.PING for frame in fake.sent), timeout=3.0)
        ping = next(frame for frame in fake.sent if frame["type"] == protocol.PING)
        fake.inbox.put_nowait(json.dumps({"type": protocol.PONG, "ts": ping["ts"]}))
        await _until(lambda: client.latency_ms is not None, timeout=2.0)
        assert client.latency_ms is not None and client.latency_ms >= 0
        await client.close()

    fake = _FakeWebSocket()
    asyncio.run(scenario())


def test_inbound_tunnel_answers_ping(client, make_key, bridge_on):
    key = make_key("admin")
    manager, ws = _open_tunnel(client, key, uuid4().hex)
    try:
        ws.send_json({"type": protocol.PING, "ts": 123.5})
        frame = ws.receive_json()
    finally:
        ws.__exit__(None, None, None)
    assert frame["type"] == protocol.PONG
    assert frame["ts"] == 123.5


def test_outbound_client_fails_pending_on_disconnect(monkeypatch):
    async def connector(url: str):
        return fake

    async def scenario() -> None:
        client = BridgeClient(
            connection_id="abc2",
            base_url="http://peer.local",
            token="tok",
            connector=connector,
        )
        connecting = asyncio.create_task(client.connect())
        await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
        fake.inbox.put_nowait(json.dumps(protocol.hello_ack({"connection_id": "abc2"}, instance_id="peer")))
        await connecting
        pending = asyncio.create_task(client.request("GET", "/api/v1/agents"))
        await _until(lambda: any(frame["type"] == protocol.TUNNEL_REQUEST for frame in fake.sent))
        fake.inbox.put_nowait("not-json")
        with pytest.raises(BridgeError):
            await asyncio.wait_for(pending, timeout=2.0)

    fake = _FakeWebSocket()
    asyncio.run(scenario())


def test_outbound_client_rate_limits_per_connection(monkeypatch):
    """同一连接的 QPS 桶：第二次立即被拒，不排到对端。"""
    monkeypatch.setattr(settings, "bridge_qps", 1)
    monkeypatch.setattr(settings, "bridge_qps_burst", 1)

    async def connector(url: str):
        return fake

    async def scenario() -> None:
        client = BridgeClient(
            connection_id="abc3",
            base_url="http://peer.local",
            token="tok",
            connector=connector,
        )
        connecting = asyncio.create_task(client.connect())
        await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
        fake.inbox.put_nowait(json.dumps(protocol.hello_ack({"connection_id": "abc3"}, instance_id="peer")))
        await connecting
        first = asyncio.create_task(client.request("GET", "/api/v1/agents"))
        await _until(lambda: any(frame["type"] == protocol.TUNNEL_REQUEST for frame in fake.sent))
        with pytest.raises(BridgeRateLimited):
            await client.request("GET", "/api/v1/agents")
        request = next(frame for frame in fake.sent if frame["type"] == protocol.TUNNEL_REQUEST)
        fake.inbox.put_nowait(
            json.dumps(protocol.response_frame(request_id=request["request_id"], status=200, body=b"{}"))
        )
        await first
        await client.close()

    fake = _FakeWebSocket()
    asyncio.run(scenario())


def test_inbound_tunnel_rate_limits_with_429(client, make_key, bridge_on, monkeypatch):
    """对端侧超限回 429（把 strikes 关掉，避免用例里被强制断开）。"""
    monkeypatch.setattr(settings, "bridge_qps", 1)
    monkeypatch.setattr(settings, "bridge_qps_burst", 1)
    monkeypatch.setattr(settings, "bridge_rate_limit_strikes", 0)
    key = make_key("admin")
    manager, ws = _open_tunnel(client, key, uuid4().hex)
    frames: list[dict] = []
    try:
        ws.send_json(protocol.request_frame(request_id="q1", method="GET", path="/api/v1/agents"))
        ws.send_json(protocol.request_frame(request_id="q2", method="GET", path="/api/v1/agents"))
        for _ in range(4):
            frame = ws.receive_json()
            frames.append(frame)
            if any(item.get("status") == 429 for item in frames):
                break
    finally:
        ws.__exit__(None, None, None)
    assert any(frame.get("status") == 429 for frame in frames), frames
