"""bridge/tunnel.py：入站隧道的逐帧派发与握手拒绝路径。

出站侧（client/manager/service）已有专门的文件；这里只测**对端发过来之后**
这一段：帧太大怎么办、路径被策略拒了怎么办、响应体超限怎么报错、握手不合格时
用什么 close code。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.security import Principal
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import BridgeConnection
from app.services.bridge import protocol, service
from app.services.bridge import tunnel as tunnel_mod
from app.services.identity.ws_auth import WS_CLOSE_POLICY

REQUEST_ID = "req-1"


class _FakeWebSocket:
    def __init__(self, script: list | None = None) -> None:
        self.sent: list[dict] = []
        self.accepted = False
        self.closed: tuple[int, str | None] | None = None
        self.script = list(script or [])
        self.scope: dict = {}
        self.fail_send: Exception | None = None

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, text: str) -> None:
        if self.fail_send is not None:
            raise self.fail_send
        self.sent.append(protocol.decode_frame(text))

    async def receive_text(self) -> str:
        if not self.script:
            raise RuntimeError("客户端已断开")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self.closed = (code, reason)


class _FakeTunnel:
    def __init__(self, app=None) -> None:
        self.sent: list[dict] = []
        self.closed = False
        self.tenant_id = DEFAULT_TENANT
        self.connection_id = "conn-1"
        self.raw_key = "raw-key"
        self.app = app
        self.semaphore = asyncio.Semaphore(2)

    async def send(self, frame: dict) -> bool:
        self.sent.append(frame)
        return True


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Tunnel.send / drain
# ---------------------------------------------------------------------------


def test_send_refuses_when_closed():
    async def scenario():
        tunnel = tunnel_mod.Tunnel(_FakeWebSocket(), connection_id="c", tenant_id="t", raw_key="k", app=None)
        tunnel.closed = True
        assert await tunnel.send({"type": protocol.PING}) is False

    _run(scenario())


def test_send_reports_failure_for_oversized_frame(monkeypatch):
    monkeypatch.setattr(settings, "bridge_max_frame_bytes", 32)

    async def scenario():
        ws = _FakeWebSocket()
        tunnel = tunnel_mod.Tunnel(ws, connection_id="c", tenant_id="t", raw_key="k", app=None)
        assert await tunnel.send({"type": "x", "pad": "y" * 500}) is False
        assert ws.sent == []

    _run(scenario())


def test_send_marks_closed_when_socket_raises():
    async def scenario():
        ws = _FakeWebSocket()
        ws.fail_send = OSError("pipe broken")
        tunnel = tunnel_mod.Tunnel(ws, connection_id="c", tenant_id="t", raw_key="k", app=None)
        assert await tunnel.send({"type": protocol.PING}) is False
        assert tunnel.closed is True

    _run(scenario())


def test_drain_cancels_spawned_tasks():
    async def scenario():
        tunnel = tunnel_mod.Tunnel(_FakeWebSocket(), connection_id="c", tenant_id="t", raw_key="k", app=None)
        cancelled: list[bool] = []

        async def forever():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

        tunnel.spawn(forever())
        await asyncio.sleep(0)
        await tunnel.drain()
        assert cancelled == [True]

    _run(scenario())


# ---------------------------------------------------------------------------
# handle_request
# ---------------------------------------------------------------------------


def _events(*items):
    async def generator(*_args, **_kwargs):
        for item in items:
            yield item

    return generator


def test_handle_request_ignores_frame_without_request_id():
    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(tunnel, {"method": "GET", "path": "/api/v1/agents"})
        assert tunnel.sent == []

    _run(scenario())


def test_handle_request_rejects_denied_path(monkeypatch):
    audits: list[tuple] = []
    monkeypatch.setattr(tunnel_mod, "audit", lambda *args: audits.append(args))

    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(
            tunnel, {"request_id": REQUEST_ID, "method": "GET", "path": "/api/v1/governance/audit"}
        )
        assert tunnel.sent[-1]["status"] == 403
        assert b"bridge_tunnel_denied" in protocol.decode_body(tunnel.sent[-1]["body"])
        assert audits and audits[-1][3] == 403

    _run(scenario())


def test_handle_request_rejects_bad_body_encoding(monkeypatch):
    monkeypatch.setattr(tunnel_mod, "audit", lambda *args: None)

    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(
            tunnel,
            {
                "request_id": REQUEST_ID,
                "method": "POST",
                "path": "/api/v1/conversations/c1/messages",
                "body": "@@@not-base64@@@",
            },
        )
        assert tunnel.sent[-1]["status"] == 400

    _run(scenario())


def test_handle_request_rejects_oversized_request_body(monkeypatch):
    monkeypatch.setattr(tunnel_mod, "audit", lambda *args: None)
    monkeypatch.setattr(settings, "bridge_max_frame_bytes", 8)

    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(
            tunnel,
            {
                "request_id": REQUEST_ID,
                "method": "POST",
                "path": "/api/v1/conversations/c1/messages",
                "body": protocol.encode_body(b"x" * 64),
            },
        )
        assert tunnel.sent[-1]["status"] == 413

    _run(scenario())


def test_handle_request_returns_buffered_body(monkeypatch):
    monkeypatch.setattr(tunnel_mod, "audit", lambda *args: None)
    monkeypatch.setattr(
        tunnel_mod,
        "iter_dispatch",
        _events(
            {"event": "start", "status": 200, "headers": [(b"content-type", b"application/json")]},
            {"event": "chunk", "data": b'{"ok":'},
            {"event": "chunk", "data": b"true}"},
        ),
    )

    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(
            tunnel, {"request_id": REQUEST_ID, "method": "GET", "path": "/api/v1/agents"}
        )
        frame = tunnel.sent[-1]
        assert frame["status"] == 200
        assert protocol.decode_body(frame["body"]) == b'{"ok":true}'

    _run(scenario())


def test_handle_request_truncates_oversized_response_to_502(monkeypatch):
    """响应体超过单帧上限时必须报 502，而不是把截断的 body 当 200 发回去。"""
    audits: list[tuple] = []
    monkeypatch.setattr(tunnel_mod, "audit", lambda *args: audits.append(args))
    monkeypatch.setattr(settings, "bridge_max_frame_bytes", 16)
    monkeypatch.setattr(
        tunnel_mod,
        "iter_dispatch",
        _events(
            {"event": "start", "status": 200, "headers": [(b"content-type", b"application/json")]},
            {"event": "chunk", "data": b"x" * 64},
        ),
    )

    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(
            tunnel, {"request_id": REQUEST_ID, "method": "GET", "path": "/api/v1/agents"}
        )
        assert tunnel.sent[-1]["status"] == 502
        assert audits[-1][3] == 502

    _run(scenario())


def test_handle_request_streams_sse(monkeypatch):
    monkeypatch.setattr(tunnel_mod, "audit", lambda *args: None)
    monkeypatch.setattr(
        tunnel_mod,
        "iter_dispatch",
        _events(
            {"event": "start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]},
            {"event": "chunk", "data": b"data: 1\n\n"},
        ),
    )

    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(
            tunnel, {"request_id": REQUEST_ID, "method": "GET", "path": "/api/v1/agents"}
        )
        kinds = [frame["type"] for frame in tunnel.sent]
        assert kinds == [protocol.STREAM_START, protocol.STREAM_CHUNK, protocol.STREAM_END]
        assert tunnel.sent[-1]["request_id"] == REQUEST_ID

    _run(scenario())


def test_handle_request_maps_dispatch_error_without_start_to_502(monkeypatch):
    monkeypatch.setattr(tunnel_mod, "audit", lambda *args: None)
    monkeypatch.setattr(
        tunnel_mod,
        "iter_dispatch",
        _events({"event": "error", "message": "peer dispatch failed"}),
    )

    async def scenario():
        tunnel = _FakeTunnel()
        await tunnel_mod.handle_request(
            tunnel, {"request_id": REQUEST_ID, "method": "GET", "path": "/api/v1/agents"}
        )
        assert tunnel.sent[-1]["status"] == 502
        assert b"bridge_error" in protocol.decode_body(tunnel.sent[-1]["body"])

    _run(scenario())


def test_header_value_is_case_insensitive():
    headers = [(b"Content-Type", b"application/json"), (b"x-other", b"1")]
    assert tunnel_mod.header_value(headers, "content-type") == "application/json"
    assert tunnel_mod.header_value(headers, "missing") == ""


# ---------------------------------------------------------------------------
# 握手
# ---------------------------------------------------------------------------


def test_read_hello_rejects_wrong_type():
    async def scenario():
        ws = _FakeWebSocket([protocol.encode_frame({"type": protocol.PING})])
        assert await tunnel_mod._read_hello(ws) is None

    _run(scenario())


def test_read_hello_rejects_unparsable_frame():
    async def scenario():
        ws = _FakeWebSocket(["not-json"])
        assert await tunnel_mod._read_hello(ws) is None

    _run(scenario())


def _principal() -> Principal:
    return Principal(key_id="k-1", name="admin", role="admin", tenant_id=DEFAULT_TENANT, user_id="u-1")


@pytest.fixture
def db():
    with SessionLocal() as session:
        token = set_tenant(DEFAULT_TENANT)
        try:
            yield session
        finally:
            reset_tenant(token)


def test_serve_connection_closes_when_hello_missing():
    async def scenario():
        ws = _FakeWebSocket([])
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)
        assert ws.accepted is True
        assert ws.closed is not None and ws.closed[0] == WS_CLOSE_POLICY

    _run(scenario())


def test_serve_connection_rejects_protocol_mismatch():
    hello = protocol.hello_frame(connection_id="abc123", instance_id="peer", peer_base_url="https://p")

    async def scenario():
        ws = _FakeWebSocket([protocol.encode_frame({**hello, "protocol": 999})])
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)
        assert ws.sent[-1]["type"] == protocol.HELLO_ERROR
        assert ws.closed is not None and ws.closed[0] == WS_CLOSE_POLICY

    _run(scenario())


@pytest.mark.parametrize("bad_id", ["", "has space", "x" * 80, "abc-123"])
def test_serve_connection_rejects_bad_connection_id(bad_id):
    hello = protocol.hello_frame(connection_id=bad_id, instance_id="peer", peer_base_url="https://p")

    async def scenario():
        ws = _FakeWebSocket([protocol.encode_frame(hello)])
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)
        assert ws.closed is not None and ws.closed[1] == "bad connection id"

    _run(scenario())


def test_serve_connection_closes_when_identity_setup_fails(monkeypatch):
    hello = protocol.hello_frame(connection_id="abc123", instance_id="peer", peer_base_url="https://p")

    def boom(*args, **kwargs):
        raise RuntimeError("数据库挂了")

    monkeypatch.setattr(tunnel_mod, "ensure_identity", boom)

    async def scenario():
        ws = _FakeWebSocket([protocol.encode_frame(hello)])
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)
        assert ws.closed is not None and ws.closed[1] == "setup failed"

    _run(scenario())


def test_serve_connection_answers_ping_and_cleans_up(monkeypatch):
    hello = protocol.hello_frame(connection_id="abc123", instance_id="peer", peer_base_url="https://p")

    async def scenario():
        ws = _FakeWebSocket(
            [
                protocol.encode_frame(hello),
                protocol.encode_frame({"type": protocol.PING, "ts": 123.5}),
                RuntimeError("客户端断开"),
            ]
        )
        monkeypatch.setattr(tunnel_mod, "ensure_identity", lambda *a, **k: (SimpleNamespace(id="u1"), "raw"))
        monkeypatch.setattr(tunnel_mod, "upsert_inbound", lambda *a, **k: None)
        monkeypatch.setattr(tunnel_mod, "_cleanup", lambda *a, **k: None)
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)

        assert ws.sent[0]["type"] == protocol.HELLO_ACK
        assert ws.sent[-1] == {"type": protocol.PONG, "ts": 123.5}

    _run(scenario())


# ---------------------------------------------------------------------------
# upsert_inbound
# ---------------------------------------------------------------------------


def test_upsert_inbound_creates_then_updates(db):
    created = tunnel_mod.upsert_inbound(
        db,
        tenant_id=DEFAULT_TENANT,
        connection_id="inbound-1",
        peer_base_url="https://peer.example",
        peer_instance_id="peer-1",
        capabilities=["agents", 7],
    )
    assert created.direction == service.DIRECTION_INBOUND
    assert created.status == service.STATUS_CONNECTED

    updated = tunnel_mod.upsert_inbound(
        db,
        tenant_id=DEFAULT_TENANT,
        connection_id="inbound-1",
        peer_base_url="https://peer.example",
        peer_instance_id="peer-2",
        capabilities=["runs"],
    )
    assert updated.id == created.id
    assert updated.peer_instance_id == "peer-2"
    assert updated.capabilities == ["runs"]
    assert updated.last_error is None
    assert db.query(BridgeConnection).filter(BridgeConnection.connection_id == "inbound-1").count() == 1
