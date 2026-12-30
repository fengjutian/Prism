"""bridge 的边界分支：入站侧的错误分支与参数校验边界。

`tests/integrations/test_bridge_tunnel.py` 已经覆盖了握手拒绝、帧超限、
响应体截断等**主干**路径；这里补的是剩下的**分支**：

* 入站循环：畸形帧跳过、对端静默判死、连续超限断开；
* 「失败也不能打断隧道」这三条保证：审计失败、心跳写库失败、断开清理失败；
* 派发侧：应用内部异常映射成 `bridge.error`，而不是把整条 WS 拖死；
* 帧大小的两条上限（bytes / str）与「帧必须带 type」的校验；
* 令牌桶的「rate <= 0 表示不限流」。
"""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.security import Principal
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.services.bridge import dispatch, protocol, service
from app.services.bridge import manager as manager_mod
from app.services.bridge import tunnel as tunnel_mod
from app.services.bridge.ratelimit import TokenBucket
from app.services.identity.ws_auth import WS_CLOSE_RATE_LIMITED


def _principal() -> Principal:
    return Principal(key_id="k-1", name="admin", role="admin", tenant_id=DEFAULT_TENANT, user_id="u-1")


def _run(coro):
    return asyncio.run(coro)


class _FakeWebSocket:
    """对端脚本化：字符串是收到的帧文本，异常是断开，``None`` 表示一直沉默。"""

    def __init__(self, script: list | None = None) -> None:
        self.sent: list[dict] = []
        self.accepted = False
        self.closed: tuple[int, str | None] | None = None
        # 一次连接可能关两次（限流断开 + 收尾再关一次），所以留全部记录。
        self.closes: list[tuple[int, str | None]] = []
        self.script = list(script or [])
        self.scope: dict = {}

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, text: str) -> None:
        self.sent.append(protocol.decode_frame(text))

    async def receive_text(self) -> str:
        if not self.script:
            raise RuntimeError("客户端已断开")
        item = self.script.pop(0)
        if item is None:
            # 一直不说话：用来触发心跳超时。
            await asyncio.sleep(3600)
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self.closed = (code, reason)
        self.closes.append((code, reason))


def _stub_identity(monkeypatch) -> None:
    monkeypatch.setattr(tunnel_mod, "ensure_identity", lambda *a, **k: (SimpleNamespace(id="u1"), "raw"))
    monkeypatch.setattr(tunnel_mod, "upsert_inbound", lambda *a, **k: None)
    monkeypatch.setattr(tunnel_mod, "_cleanup", lambda *a, **k: None)


# ---------------------------------------------------------------------------
# 入站循环：畸形帧 / 静默判死 / 连续超限
# ---------------------------------------------------------------------------


def test_serve_connection_skips_malformed_frames(monkeypatch):
    """对端发了坏帧不能把隧道带崩：跳过这一帧，后面的正常帧照常处理。"""
    hello = protocol.hello_frame(connection_id="abc123", instance_id="peer", peer_base_url="https://p")
    _stub_identity(monkeypatch)

    async def scenario():
        ws = _FakeWebSocket(
            [
                protocol.encode_frame(hello),
                "not-json",
                protocol.encode_frame({"type": protocol.PING, "ts": 7}),
                RuntimeError("客户端断开"),
            ]
        )
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)
        assert ws.sent[-1] == {"type": protocol.PONG, "ts": 7}

    _run(scenario())


def test_serve_connection_treats_silence_as_dead_peer(monkeypatch):
    """对端两个心跳不说话就算死了：循环退出，连接被回收。"""
    hello = protocol.hello_frame(connection_id="abc123", instance_id="peer", peer_base_url="https://p")
    _stub_identity(monkeypatch)
    monkeypatch.setattr(settings, "bridge_heartbeat_seconds", 0.01)

    async def scenario():
        ws = _FakeWebSocket([protocol.encode_frame(hello), None])
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)
        assert ws.closed is not None

    _run(scenario())


def test_serve_connection_closes_after_rate_limit_strikes(monkeypatch):
    """连续超限到阈值就断开，让对端退避重连，而不是继续互相打。"""

    class _AlwaysLimited:
        def __init__(self, rate: float, burst: float | None = None) -> None:
            self.strikes = 0

        def take(self, cost: float = 1.0) -> bool:
            return False

    hello = protocol.hello_frame(connection_id="abc123", instance_id="peer", peer_base_url="https://p")
    _stub_identity(monkeypatch)
    monkeypatch.setattr(tunnel_mod, "TokenBucket", _AlwaysLimited)
    monkeypatch.setattr(settings, "bridge_rate_limit_strikes", 1)

    async def scenario():
        ws = _FakeWebSocket(
            [
                protocol.encode_frame(hello),
                protocol.encode_frame(
                    {
                        "type": protocol.TUNNEL_REQUEST,
                        "request_id": "r1",
                        "method": "GET",
                        "path": "/api/v1/agents",
                    }
                ),
            ]
        )
        with SessionLocal() as db:
            await tunnel_mod.serve_connection(ws, principal=_principal(), db=db)
        # 先回一条 429，再按限流 close code 断开。
        assert any(frame.get("status") == 429 for frame in ws.sent)
        assert WS_CLOSE_RATE_LIMITED in [code for code, _ in ws.closes]

    _run(scenario())


# ---------------------------------------------------------------------------
# 「失败也不能打断隧道」三条保证
# ---------------------------------------------------------------------------


def test_audit_failure_does_not_break_tunnel(monkeypatch):
    """审计写库失败只记日志，隧道照样把响应发回去。"""

    class _BoomAudit:
        def __init__(self, db) -> None:
            self.db = db

        def record(self, *, action: str, **kwargs) -> None:
            if action == "bridge.tunnel":
                raise RuntimeError("审计库挂了")

    monkeypatch.setattr(tunnel_mod, "AuditService", _BoomAudit)
    monkeypatch.setattr(tunnel_mod, "audit", tunnel_mod.audit)

    async def scenario():
        tunnel = SimpleNamespace(
            tenant_id=DEFAULT_TENANT,
            connection_id="conn-1",
            raw_key="raw-key",
            app=None,
            sent=[],
            closed=False,
            semaphore=asyncio.Semaphore(2),
            spawn=lambda *_: None,
        )

        async def send(frame: dict) -> bool:
            tunnel.sent.append(frame)
            return True

        tunnel.send = send  # type: ignore[attr-defined]
        monkeypatch.setattr(
            tunnel_mod,
            "iter_dispatch",
            _events({"event": "start", "status": 200, "headers": []}),
        )
        await tunnel_mod.handle_request(tunnel, {"request_id": "r1", "method": "GET", "path": "/api/v1/agents"})
        assert tunnel.sent[-1]["status"] == 200

    _run(scenario())


def test_touch_failure_does_not_break_tunnel(monkeypatch):
    """心跳写库失败只记 debug：连接继续活着。"""

    def boom() -> None:
        raise RuntimeError("库挂了")

    monkeypatch.setattr(tunnel_mod, "SessionLocal", boom)

    tunnel = SimpleNamespace(tenant_id=DEFAULT_TENANT, connection_id="conn-1")
    tunnel_mod._touch(tunnel)  # 不抛异常即达标


def test_cleanup_failure_does_not_escape(monkeypatch):
    """断开清理失败只记 warning：不能让 serve_connection 带着异常退出。"""

    def boom(*args, **kwargs) -> None:
        raise RuntimeError("库挂了")

    monkeypatch.setattr(tunnel_mod, "disable_identity", boom)
    tunnel_mod._cleanup(DEFAULT_TENANT, "conn-1")  # 不抛异常即达标


# ---------------------------------------------------------------------------
# 派发侧：应用异常映射成 bridge.error
# ---------------------------------------------------------------------------


def test_dispatch_maps_application_error_to_bridge_error():
    async def scenario():
        async def app(scope, receive, send) -> None:
            raise RuntimeError("应用炸了")

        events = []
        async for event in dispatch.iter_dispatch(app, method="GET", path="/api/v1/agents"):
            events.append(event)
        return events

    events = _run(scenario())
    assert events == [{"event": "error", "message": "应用炸了"}]


# ---------------------------------------------------------------------------
# 帧大小的两条上限与帧结构校验
# ---------------------------------------------------------------------------


def test_decode_frame_rejects_oversized_bytes(monkeypatch):
    monkeypatch.setattr(settings, "bridge_max_frame_bytes", 16)
    with pytest.raises(protocol.FrameTooLarge):
        protocol.decode_frame(b"x" * 32)


def test_decode_frame_accepts_bytes_within_limit(monkeypatch):
    monkeypatch.setattr(settings, "bridge_max_frame_bytes", 1024)
    assert protocol.decode_frame(b'{"type":"ping"}') == {"type": "ping"}


def test_decode_frame_rejects_oversized_text(monkeypatch):
    monkeypatch.setattr(settings, "bridge_max_frame_bytes", 16)
    with pytest.raises(protocol.FrameTooLarge):
        protocol.decode_frame('{"type":"ping","pad":"' + "x" * 64 + '"}')


@pytest.mark.parametrize("payload", ["[1,2]", '{"type":123}', '{"no":"type"}'])
def test_decode_frame_requires_object_with_string_type(payload):
    with pytest.raises(ValueError):
        protocol.decode_frame(payload)


# ---------------------------------------------------------------------------
# 令牌桶：rate <= 0 表示不限流
# ---------------------------------------------------------------------------


def test_token_bucket_without_rate_is_unlimited():
    bucket = TokenBucket(rate=0)
    assert bucket.take() is True
    assert bucket.take() is True
    assert bucket.tokens >= 0


def test_token_bucket_exposes_remaining_tokens():
    bucket = TokenBucket(rate=1, burst=2)
    assert bucket.take() is True
    assert bucket.tokens == pytest.approx(1.0)


def _events(*items: dict):
    async def generator(*_args, **_kwargs):
        for item in items:
            yield item

    return generator


# ---------------------------------------------------------------------------
# manager：启动恢复 / 重连守护 / 状态回写
# ---------------------------------------------------------------------------


class _FakeClient:
    """够 BridgeManager 用的最小客户端。"""

    def __init__(self, *, connection_id: str, base_url: str, token: str = "") -> None:
        self.connection_id = connection_id
        self.base_url = base_url
        self.token = token
        self.peer_instance_id = "peer-1"
        self.connect_error: Exception | None = None
        self.closed = False
        self._reader: asyncio.Future[None] | None = None

    async def connect(self) -> None:
        if self.connect_error is not None:
            raise self.connect_error
        self._reader = asyncio.get_running_loop().create_future()

    async def close(self) -> None:
        self.closed = True

    def finish_reader(self) -> None:
        assert self._reader is not None
        self._reader.set_result(None)


class _DummySession:
    """只服务 restore()：它只需要 `db.get(BridgeConnection, id)` 拿到一行。"""

    def __init__(self, row: object | None) -> None:
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def get(self, _model, _identity):
        return self.row


@pytest.fixture
def mgr(monkeypatch):
    monkeypatch.setattr(settings, "bridge_enabled", True)
    # 密钥要能被解成 base64：出站连接的凭据就是用它加密的。
    monkeypatch.setattr(settings, "secrets_key", base64.b64encode(b"x" * 32).decode())
    return manager_mod.BridgeManager()


def _create_outbound(principal: Principal) -> str:
    with SessionLocal() as db:
        token = set_tenant(principal.tenant_id)
        try:
            record, _secret = service.create_outbound(
                db,
                principal,
                name="peer",
                base_url="https://peer.example",
                api_key="secret-key",
            )
            connection_id = record.connection_id
        finally:
            reset_tenant(token)
    return connection_id


def test_mark_writes_status_to_database(mgr):
    """状态回写是后台任务落库的唯一路径：真实现要真的改到那一行。"""
    principal = _principal()
    connection_id = _create_outbound(principal)

    mgr._mark(principal.tenant_id, connection_id, status=service.STATUS_CONNECTED)

    with SessionLocal() as db:
        token = set_tenant(principal.tenant_id)
        try:
            record = service.get_by_connection_id(db, connection_id)
            assert record is not None
            assert record.status == service.STATUS_CONNECTED
        finally:
            reset_tenant(token)


def test_mark_survives_database_failure(mgr, monkeypatch):
    """落库失败只记 warning：不能让守护任务跟着炸。"""

    def boom(*args, **kwargs):
        raise RuntimeError("库挂了")

    monkeypatch.setattr(manager_mod.service, "get_by_connection_id", boom)
    mgr._mark("tenant-a", "conn-1", status=service.STATUS_ERROR)  # 不抛异常即达标


def test_load_secret_returns_peer_secret_and_base_url(mgr):
    principal = _principal()
    connection_id = _create_outbound(principal)

    secret, base_url = mgr._load_secret(principal.tenant_id, connection_id)

    assert secret == "secret-key"
    assert base_url.startswith("https://peer.example")


def test_restore_skips_row_deleted_in_the_meantime(mgr, monkeypatch):
    """恢复期间这行被删了：跳过，不报错。"""
    record = SimpleNamespace(
        id="row-1",
        connection_id="bcn_1",
        tenant_id="tenant-a",
        status=service.STATUS_CONNECTED,
    )
    monkeypatch.setattr(service, "list_connections", lambda db, direction=None: [record])
    monkeypatch.setattr(manager_mod, "SessionLocal", lambda: _DummySession(None))

    started: list[str] = []

    async def fake_start(rec, token):
        started.append(rec.connection_id)

    monkeypatch.setattr(mgr, "start_connection", fake_start)
    _run(mgr.restore())

    assert started == []


def test_restore_marks_error_when_start_fails(mgr, monkeypatch):
    """恢复时连不上：记一条 ERROR，别的连接照常恢复。"""
    record = SimpleNamespace(
        id="row-1",
        connection_id="bcn_1",
        tenant_id="tenant-a",
        status=service.STATUS_CONNECTED,
    )
    monkeypatch.setattr(service, "list_connections", lambda db, direction=None: [record])
    monkeypatch.setattr(service, "peer_secret", lambda rec: "tok")
    monkeypatch.setattr(manager_mod, "SessionLocal", lambda: _DummySession(SimpleNamespace(tenant_id="tenant-a")))

    async def boom_start(rec, token):
        raise RuntimeError("连不上")

    monkeypatch.setattr(mgr, "start_connection", boom_start)
    marks: list[dict] = []
    monkeypatch.setattr(mgr, "_mark", lambda tenant, cid, **kwargs: marks.append(kwargs))

    _run(mgr.restore())

    assert [mark["status"] for mark in marks] == [service.STATUS_ERROR]


def test_supervise_returns_when_client_vanished(mgr):
    """连接已经被摘掉：守护直接返回，不空转。"""

    async def scenario():
        await mgr._supervise("never-seen")

    _run(scenario())


def test_supervise_stops_right_after_marking_disconnected(mgr, monkeypatch):
    """进程正在退出：标记完断开就别再重连了。"""
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds, *args, **kwargs):
        if seconds >= 1.0:
            return None
        return await real_sleep(seconds, *args, **kwargs)

    monkeypatch.setattr(manager_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(mgr, "_load_secret", lambda tenant, cid: ("tok", "https://peer.example"))

    async def scenario():
        def record_mark(tenant_id, connection_id, **kwargs):
            if kwargs.get("status") == service.STATUS_DISCONNECTED:
                mgr._stopping = True

        monkeypatch.setattr(mgr, "_mark", record_mark)
        client = _FakeClient(connection_id="bcn_1", base_url="https://peer.example")
        mgr._clients["bcn_1"] = client
        mgr._tenants["bcn_1"] = "tenant-a"
        client._reader = asyncio.get_running_loop().create_future()
        client.finish_reader()
        await mgr._supervise("bcn_1")

    _run(scenario())

    # 退出前没有再走过重连：_clients 里不会被塞进新客户端。
    assert "bcn_1" not in mgr._clients


def test_supervise_stops_during_reconnect_backoff(mgr, monkeypatch):
    """退避等待期间进程开始退出：这一轮重连就不再试了。"""
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds, *args, **kwargs):
        if seconds >= 1.0:  # 退避用的大值：把「正在退出」放在等待期间
            mgr._stopping = True
            return None
        return await real_sleep(seconds, *args, **kwargs)

    monkeypatch.setattr(manager_mod.asyncio, "sleep", fake_sleep)

    async def scenario():
        monkeypatch.setattr(mgr, "_mark", lambda *a, **k: None)
        client = _FakeClient(connection_id="bcn_1", base_url="https://peer.example")
        mgr._clients["bcn_1"] = client
        mgr._tenants["bcn_1"] = "tenant-a"
        client._reader = asyncio.get_running_loop().create_future()
        client.finish_reader()
        await mgr._supervise("bcn_1")

    _run(scenario())

    assert "bcn_1" not in mgr._clients


def test_supervise_marks_error_when_reconnect_fails(mgr, monkeypatch):
    """重连失败：记 ERROR 并退避重试，不把守护静默掐掉。"""
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds, *args, **kwargs):
        if seconds >= 1.0:  # 退避用的大值直接跳过
            return None
        return await real_sleep(seconds, *args, **kwargs)

    monkeypatch.setattr(manager_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(mgr, "_load_secret", lambda tenant, cid: ("tok", "https://peer.example"))

    class _FailingClient(_FakeClient):
        async def connect(self) -> None:
            raise RuntimeError("连不上")

    monkeypatch.setattr(manager_mod, "BridgeClient", _FailingClient)

    marks: list[dict] = []

    def record_mark(tenant_id, connection_id, **kwargs):
        marks.append({"tenant": tenant_id, "connection": connection_id, **kwargs})
        if kwargs.get("status") == service.STATUS_ERROR:
            mgr._stopping = True  # 记完 ERROR 就停，避免测试里无限重试

    async def scenario():
        monkeypatch.setattr(mgr, "_mark", record_mark)
        client = _FakeClient(connection_id="bcn_1", base_url="https://peer.example")
        mgr._clients["bcn_1"] = client
        mgr._tenants["bcn_1"] = "tenant-a"
        client._reader = asyncio.get_running_loop().create_future()
        client.finish_reader()
        await mgr._supervise("bcn_1")

    _run(scenario())

    statuses = [mark["status"] for mark in marks]
    assert service.STATUS_DISCONNECTED in statuses
    assert service.STATUS_ERROR in statuses
