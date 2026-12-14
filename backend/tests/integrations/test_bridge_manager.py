"""BridgeManager：启停、路由、重连守护。

`client.py` 已有 WS 往返/心跳/断线/限流的测试；这里补的是**管理器**这一层——
谁在连、断了怎么办、请求落到哪条连接上。全部用假客户端，不打网络。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.bridge import manager as manager_mod
from app.services.bridge import service
from app.services.bridge.client import BridgeError

PEER = "https://peer.example"


class _FakeClient:
    """够 BridgeManager 用的最小客户端。

    读循环用「永不完成的 Future」表示「连接一直活着」；
    想模拟断线就 `client._reader.set_result(None)`。
    """

    def __init__(self, *, connection_id: str, base_url: str, token: str = "") -> None:
        self.connection_id = connection_id
        self.base_url = base_url
        self.token = token
        self.peer_instance_id = "peer-1"
        self.latency_ms = 42
        self.closed = False
        self.connected = False
        self.calls: list[tuple] = []
        self._reader: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    async def connect(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.closed = True

    async def request(self, method: str, path: str, **kwargs):
        self.calls.append((method, path, kwargs))
        return 200, {"content-type": "application/json"}, b"{}"

    async def open_stream(self, method: str, path: str, **kwargs):
        self.calls.append(("stream", method, path, kwargs))
        return "handle"


def _record(connection_id: str = "bcn_1", tenant_id: str = "tenant-a"):
    return SimpleNamespace(
        id="row-1",
        connection_id=connection_id,
        tenant_id=tenant_id,
        peer_base_url=PEER,
        direction=service.DIRECTION_OUTBOUND,
        status=service.STATUS_CONNECTING,
    )


@pytest.fixture
def manager(monkeypatch):
    """每个用例一个干净的管理器；`_mark` 换成记录器，不碰库。"""
    monkeypatch.setattr(settings, "bridge_enabled", True)
    monkeypatch.setattr(settings, "secrets_key", "a" * 43)
    mgr = manager_mod.BridgeManager()
    marks: list[dict] = []

    def record_mark(tenant_id, connection_id, **kwargs):
        marks.append({"tenant": tenant_id, "connection": connection_id, **kwargs})

    monkeypatch.setattr(mgr, "_mark", record_mark)
    mgr.marks = marks  # type: ignore[attr-defined]
    monkeypatch.setattr(manager_mod, "BridgeClient", _FakeClient)
    return mgr


def test_start_connection_refuses_when_bridge_disabled(manager, monkeypatch):
    monkeypatch.setattr(settings, "bridge_enabled", False)
    with pytest.raises(BridgeError):
        asyncio.run(manager.start_connection(_record(), "tok"))


def test_start_connection_registers_and_marks_connected(manager):
    async def scenario():
        client = await manager.start_connection(_record(), "tok")
        assert client.connected is True
        assert manager.is_connected("bcn_1") is True
        assert manager.latency_ms("bcn_1") == 42

        await manager.stop_connection("bcn_1")
        assert client.closed is True
        assert manager.is_connected("bcn_1") is False

    asyncio.run(scenario())

    assert [mark["status"] for mark in manager.marks] == [
        service.STATUS_CONNECTED,
        service.STATUS_DISCONNECTED,
    ]
    assert manager.marks[0]["peer_instance_id"] == "peer-1"


def test_stop_connection_unknown_id_is_a_noop(manager):
    asyncio.run(manager.stop_connection("never-seen", update_status=False))
    assert manager.marks == []


def test_stop_all_closes_every_connection(manager):
    async def scenario():
        await manager.start_connection(_record("bcn_a"), "tok")
        await manager.start_connection(_record("bcn_b"), "tok")
        await manager.stop_all()

    asyncio.run(scenario())

    assert manager.is_connected("bcn_a") is False
    assert manager.is_connected("bcn_b") is False
    # update_status=False：批量停止不把状态写成 disconnected（进程正在退出）
    assert all(mark.get("status") != service.STATUS_DISCONNECTED for mark in manager.marks)


def test_client_for_unknown_raises_503(manager):
    with pytest.raises(AppError) as exc:
        manager.client_for("missing")
    assert exc.value.status_code == 503
    assert exc.value.code == "bridge_unavailable"


def test_request_and_open_stream_delegate_to_the_client(manager):
    async def scenario():
        await manager.start_connection(_record(), "tok")
        first = await manager.request("bcn_1", "GET", "/api/v1/agents", timeout=5)
        stream = await manager.open_stream("bcn_1", "GET", "/api/v1/runs/r1/events/stream")
        client = manager.client_for("bcn_1")
        assert client.calls[0][:2] == ("GET", "/api/v1/agents")
        assert client.calls[0][2] == {"timeout": 5}
        return first, stream

    first, stream = asyncio.run(scenario())
    assert first == (200, {"content-type": "application/json"}, b"{}")
    assert stream == "handle"


def test_restore_is_noop_when_bridge_disabled(manager, monkeypatch):
    monkeypatch.setattr(settings, "bridge_enabled", False)
    called: list[str] = []
    monkeypatch.setattr(manager, "start_connection", lambda *a, **k: called.append("x"))
    asyncio.run(manager.restore())
    assert called == []


def test_restore_only_reconnects_connected_outbound(manager, monkeypatch):
    live = _record("bcn_live")
    live.status = service.STATUS_CONNECTED
    idle = _record("bcn_idle")
    idle.status = service.STATUS_DISCONNECTED
    records = [live, idle]
    monkeypatch.setattr(service, "list_connections", lambda db, direction=None: records)
    monkeypatch.setattr(service, "peer_secret", lambda record: "tok")
    monkeypatch.setattr(manager_mod, "SessionLocal", _DummySession)

    started: list[str] = []

    async def fake_start(record, token):
        started.append(record.connection_id)

    monkeypatch.setattr(manager, "start_connection", fake_start)
    asyncio.run(manager.restore())
    assert started == ["bcn_live"]


def test_supervise_marks_disconnected_then_reconnects(manager, monkeypatch):
    """读循环结束 → 标记断开 → 退避 → 重连成功 → 标记连上。"""
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds, *args, **kwargs):
        if seconds >= 1.0:  # 退避用的大值直接跳过；驱动用的 sleep(0) 照常
            return None
        return await real_sleep(seconds, *args, **kwargs)

    monkeypatch.setattr(manager_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(manager, "_load_secret", lambda tenant, cid: ("tok", PEER))

    def record_mark(tenant_id, connection_id, **kwargs):
        manager.marks.append({"tenant": tenant_id, "connection": connection_id, **kwargs})
        # 第一次重连成功后停掉守护，避免测试里无限循环
        if kwargs.get("status") == service.STATUS_CONNECTED and len(manager.marks) >= 2:
            manager._stopping = True

    async def scenario():
        monkeypatch.setattr(manager, "_mark", record_mark)
        client = await manager.start_connection(_record(), "tok")
        # 读循环结束 = 对端断开
        client._reader.set_result(None)
        supervisor = manager._supervisors["bcn_1"]
        for _ in range(50):
            await real_sleep(0)
            if manager._stopping:
                break
        supervisor.cancel()
        return supervisor

    asyncio.run(scenario())

    statuses = [mark["status"] for mark in manager.marks]
    assert statuses[0] == service.STATUS_CONNECTED
    assert service.STATUS_DISCONNECTED in statuses
    assert statuses.count(service.STATUS_CONNECTED) >= 2


def test_load_secret_rejects_missing_connection(manager):
    with pytest.raises(LookupError):
        manager._load_secret("tenant-a", "does-not-exist")


class _DummySession:
    """只服务 restore()：它只需要 `db.get(BridgeConnection, id)` 拿到一行。"""

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def get(self, _model, _identity):
        return SimpleNamespace(tenant_id="tenant-a")
