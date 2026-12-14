"""BridgeClient 的**异常路径**：握手被拒/超时、请求超时、流式异常、发送失败。

正常路径（往返、心跳、断线、限流）已在 `test_bridge.py` 里；这里专补线上最难复现、
也最容易没人测的那一半：对端不回应时会发生什么、连接半死时 pending 会不会泄漏。
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from app.core.config import settings
from app.services.bridge import protocol
from app.services.bridge.client import BridgeClient, BridgeError, StreamHandle


class _FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.inbox: asyncio.Queue[str] = asyncio.Queue()
        self.closed = False
        self.fail_send: Exception | None = None

    async def send(self, text: str) -> None:
        if self.fail_send is not None:
            raise self.fail_send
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


def _client(fake: _FakeWebSocket, **kwargs) -> BridgeClient:
    async def connector(_url: str):
        return fake

    return BridgeClient(
        connection_id="c1",
        base_url="http://peer.local",
        token="tok",
        connector=connector,
        **kwargs,
    )


async def _connect(fake: _FakeWebSocket, **kwargs) -> BridgeClient:
    client = _client(fake, **kwargs)
    connecting = asyncio.create_task(client.connect())
    await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
    fake.inbox.put_nowait(json.dumps(protocol.hello_ack({"connection_id": "c1"}, instance_id="peer")))
    await connecting
    return client


# ---------------------------------------------------------------------------
# 握手
# ---------------------------------------------------------------------------


def test_connect_times_out_and_closes(monkeypatch):
    monkeypatch.setattr(settings, "bridge_connect_timeout_seconds", 0.05)
    fake = _FakeWebSocket()

    async def scenario():
        client = _client(fake)
        with pytest.raises(BridgeError, match="握手超时"):
            await client.connect()
        assert fake.closed is True
        assert client._ws is None

    asyncio.run(scenario())


def test_connect_rejected_by_peer(monkeypatch):
    fake = _FakeWebSocket()

    async def scenario():
        client = _client(fake)
        connecting = asyncio.create_task(client.connect())
        await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
        fake.inbox.put_nowait(json.dumps({"type": protocol.HELLO_ERROR, "reason": "配对密钥已吊销"}))
        with pytest.raises(BridgeError, match="配对密钥已吊销"):
            await connecting
        assert fake.closed is True

    asyncio.run(scenario())


def test_connect_rejects_connection_id_mismatch():
    fake = _FakeWebSocket()

    async def scenario():
        client = _client(fake)
        connecting = asyncio.create_task(client.connect())
        await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
        fake.inbox.put_nowait(json.dumps(protocol.hello_ack({"connection_id": "other-id"}, instance_id="peer")))
        with pytest.raises(BridgeError, match="connection_id"):
            await connecting

    asyncio.run(scenario())


def test_connect_rejects_protocol_version_mismatch():
    fake = _FakeWebSocket()

    async def scenario():
        client = _client(fake)
        connecting = asyncio.create_task(client.connect())
        await _until(lambda: any(frame["type"] == protocol.HELLO for frame in fake.sent))
        fake.inbox.put_nowait(json.dumps({"type": protocol.HELLO_ACK, "connection_id": "c1", "protocol": 999}))
        with pytest.raises(BridgeError, match="协议版本"):
            await connecting

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 发送 / 请求
# ---------------------------------------------------------------------------


def test_send_without_connection_raises():
    async def scenario():
        client = BridgeClient(connection_id="c1", base_url="http://peer.local", token="tok")
        with pytest.raises(BridgeError, match="尚未建立"):
            await client._send({"type": protocol.PING})

    asyncio.run(scenario())


def test_request_timeout_cleans_up_pending(monkeypatch):
    monkeypatch.setattr(settings, "bridge_request_timeout_seconds", 0.05)
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)
        with pytest.raises(BridgeError, match="响应超时"):
            await client.request("GET", "/api/v1/agents")
        # 超时后不能留下 pending，否则下一次同 id 会串包
        assert client._pending == {}
        await client.close()

    asyncio.run(scenario())


def test_request_send_failure_cleans_up_pending():
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)
        fake.fail_send = OSError("socket gone")
        with pytest.raises(OSError):
            await client.request("GET", "/api/v1/agents")
        assert client._pending == {}
        await client.close()

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 流式
# ---------------------------------------------------------------------------


def test_open_stream_timeout(monkeypatch):
    monkeypatch.setattr(settings, "bridge_request_timeout_seconds", 0.05)
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)
        with pytest.raises(BridgeError, match="流式响应超时"):
            await client.open_stream("GET", "/api/v1/runs/r1/events/stream")
        assert client._streams == {}
        await client.close()

    asyncio.run(scenario())


def test_open_stream_requires_stream_start():
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)
        task = asyncio.create_task(client.open_stream("GET", "/api/v1/runs/r1/events/stream"))
        await _until(lambda: any(frame["type"] == protocol.TUNNEL_REQUEST for frame in fake.sent))
        request = next(frame for frame in fake.sent if frame["type"] == protocol.TUNNEL_REQUEST)
        # 直接给一个 chunk，没有 start：对端实现有 bug 时要报错而不是当成正文
        fake.inbox.put_nowait(
            json.dumps(
                {
                    "type": protocol.STREAM_CHUNK,
                    "request_id": request["request_id"],
                    "data": protocol.encode_body(b"oops"),
                }
            )
        )
        with pytest.raises(BridgeError, match="stream_start"):
            await task
        await client.close()

    asyncio.run(scenario())


def test_open_stream_raises_when_connection_drops():
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)
        task = asyncio.create_task(client.open_stream("GET", "/api/v1/runs/r1/events/stream"))
        await _until(lambda: any(frame["type"] == protocol.TUNNEL_REQUEST for frame in fake.sent))
        client._fail_all(BridgeError("与对端的连接已断开"))
        with pytest.raises(BridgeError, match="已断开"):
            await task
        await client.close()

    asyncio.run(scenario())


def test_stream_handle_yields_chunks_then_stops():
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)
        task = asyncio.create_task(client.open_stream("GET", "/api/v1/runs/r1/events/stream"))
        await _until(lambda: any(frame["type"] == protocol.TUNNEL_REQUEST for frame in fake.sent))
        request = next(frame for frame in fake.sent if frame["type"] == protocol.TUNNEL_REQUEST)
        rid = request["request_id"]

        fake.inbox.put_nowait(
            json.dumps({"type": protocol.STREAM_START, "request_id": rid, "status": 200, "headers": {"x": "1"}})
        )
        handle = await task
        assert (handle.status, handle.headers) == (200, {"x": "1"})

        fake.inbox.put_nowait(
            json.dumps({"type": protocol.STREAM_CHUNK, "request_id": rid, "data": protocol.encode_body(b"hi")})
        )
        fake.inbox.put_nowait(json.dumps({"type": protocol.STREAM_END, "request_id": rid}))
        got = [chunk async for chunk in handle.chunks()]
        assert got == [b"hi"]
        await client.close()

    asyncio.run(scenario())


def test_stream_handle_raises_error_from_end_frame():
    """对端在 stream_end 里带 error：要抛出来，而不是悄悄结束。"""
    queue: asyncio.Queue = asyncio.Queue()
    handle = StreamHandle(status=200, headers={}, queue=queue)
    queue.put_nowait(BridgeError("上游 500"))

    async def scenario():
        with pytest.raises(BridgeError, match="上游 500"):
            async for _ in handle.chunks():
                pass

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 帧处理 / 便捷封装
# ---------------------------------------------------------------------------


def test_handle_ignores_unknown_frames_and_bad_pong():
    async def scenario():
        client = BridgeClient(connection_id="c1", base_url="http://peer.local", token="tok")
        client._handle({"type": "something-new"})  # 没有 request_id：直接忽略
        client._handle({"type": protocol.PONG})  # 没有数值 ts：不算 RTT
        assert client.latency_ms is None
        client._handle({"type": protocol.PONG, "ts": time.time() - 0.2})
        assert client.latency_ms is not None and client.latency_ms >= 100
        client._fail_all(BridgeError("结束"))  # 清理 hello future，避免「未 await」告警

    asyncio.run(scenario())


def test_json_request_handles_empty_and_non_json_bodies():
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)

        async def respond(body: bytes, status: int = 200) -> None:
            seen = len(fake.sent)
            task = asyncio.create_task(client.json_request("GET", "/api/v1/agents"))
            await _until(lambda: any(frame["type"] == protocol.TUNNEL_REQUEST for frame in fake.sent[seen:]))
            request = [frame for frame in fake.sent[seen:] if frame["type"] == protocol.TUNNEL_REQUEST][-1]
            fake.inbox.put_nowait(
                json.dumps(protocol.response_frame(request_id=request["request_id"], status=status, body=body))
            )
            return await task

        assert await respond(b"") == (200, None)
        assert await respond(b'{"ok": true}') == (200, {"ok": True})
        status, payload = await respond(b"<html>502</html>", status=502)
        assert (status, payload) == (502, "<html>502</html>")
        await client.close()

    asyncio.run(scenario())


def test_close_is_idempotent():
    fake = _FakeWebSocket()

    async def scenario():
        client = await _connect(fake)
        await client.close()
        await client.close()  # 第二次不该炸
        assert client._ws is None and client._reader is None and client._heartbeat_task is None

    asyncio.run(scenario())
