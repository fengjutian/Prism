"""出站 WS 客户端：一条连接复用所有业务请求。

生命周期由 `manager.py` 负责（建连、重连、状态落库）；这里只管一**次**连接内
的帧收发与请求关联。

## 三个必须自己兜住的点

1. **请求关联**：一条 WS 上并发多条请求，用 `request_id → Future` 关联。
   超时/断线时必须把在途 future 全部失败，否则调用方会一直挂着。
2. **hello 握手**：`hello_ack` 之前不能发业务帧；握手失败要给出可读错误
   （版本不匹配、connection_id 不一致、对端拒绝）。
3. **流式**：`stream_start / stream_chunk / stream_end` 进同一个队列，
   消费方按字节流读；`stream_end` 带 `error` 时要在流里暴露，而不是静默截断。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from importlib import import_module
from typing import Any
from uuid import uuid4

from app.core.config import settings
from app.services.bridge import protocol
from app.services.bridge.ratelimit import TokenBucket
from app.services.bridge.service import instance_id, websocket_url

_load_client = partial(import_module, "websockets.asyncio.client")


logger = logging.getLogger(__name__)

# 注入点：测试用它替换成内存里的假 WS，不必真的开端口。
Connector = Callable[[str], Awaitable[Any]]


async def _default_connector(url: str) -> Any:
    connect = _load_client().connect

    return await connect(
        url,
        max_size=int(settings.bridge_max_frame_bytes) + protocol.FRAME_OVERHEAD_BYTES,
        open_timeout=float(settings.bridge_connect_timeout_seconds),
        ping_interval=None,  # 心跳用应用层 ping/pong，不用 WS 控制帧
    )


class BridgeError(RuntimeError):
    """隧道层错误（对端不可达、超时、协议违规）。"""


class BridgeRateLimited(BridgeError):
    """本连接超过每秒请求上限。调用方应回 429（不是 503/502）。"""


class StreamHandle:
    """一次流式请求的句柄：先拿到状态码与头，再逐块读。"""

    def __init__(self, status: int, headers: dict[str, str], queue: asyncio.Queue) -> None:
        self.status = status
        self.headers = headers
        self._queue = queue

    async def chunks(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            if isinstance(item, Exception):
                raise item
            yield item


class BridgeClient:
    def __init__(
        self,
        *,
        connection_id: str,
        base_url: str,
        token: str,
        connector: Connector | None = None,
        on_frame: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.connection_id = connection_id
        self.base_url = base_url
        self.token = token
        self._connector = connector or _default_connector
        self._on_frame = on_frame
        self._ws: Any = None
        self._reader: asyncio.Task | None = None
        self._hello: asyncio.Future | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._streams: dict[str, asyncio.Queue] = {}
        self._send_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(max(1, int(settings.bridge_max_concurrent)))
        # 按连接限流：保护的是本进程与对端，不区分调用者是谁。
        self._bucket = TokenBucket(
            rate=float(settings.bridge_qps),
            burst=float(settings.bridge_qps_burst or settings.bridge_qps),
        )
        self._closed = False
        self.peer_instance_id = ""
        # 心跳：空闲连接不能靠「有业务帧」保活，否则对端 2×心跳没收到帧会判死。
        self._heartbeat_task: asyncio.Task | None = None
        self.latency_ms: int | None = None

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        url = f"{self.base_url}"
        ws_url = websocket_url(url, self.token)
        self._ws = await self._connector(ws_url)
        self._hello = asyncio.get_running_loop().create_future()
        self._reader = asyncio.create_task(self._read_loop())
        await self._send(
            protocol.hello_frame(
                connection_id=self.connection_id,
                instance_id=self._instance_id(),
                peer_base_url=self.base_url,
            )
        )
        try:
            ack = await asyncio.wait_for(self._hello, timeout=float(settings.bridge_connect_timeout_seconds))
        except TimeoutError as exc:
            await self.close()
            raise BridgeError("握手超时：对端没有回应 hello") from exc
        if ack.get("type") != protocol.HELLO_ACK:
            await self.close()
            raise BridgeError(str(ack.get("reason") or "对端拒绝了连接"))
        if ack.get("connection_id") != self.connection_id:
            await self.close()
            raise BridgeError("对端返回的 connection_id 与本端不一致")
        if int(ack.get("protocol") or 0) != protocol.PROTOCOL_VERSION:
            await self.close()
            raise BridgeError("对端协议版本不兼容")
        self.peer_instance_id = str(ack.get("instance_id") or "")
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    async def _heartbeat_loop(self) -> None:
        """每 `BRIDGE_HEARTBEAT_SECONDS` 发一次 ping；对端回 pong 时算 RTT。

        没有这条循环，空闲连接会在对端「2×心跳无帧即判死」的规则下被误杀——
        这正是 P2 之前的行为。
        """
        interval = max(1.0, float(settings.bridge_heartbeat_seconds))
        while not self._closed:
            await asyncio.sleep(interval)
            if self._closed:
                return
            try:
                await self._send({"type": protocol.PING, "ts": time.time()})
            except Exception:
                return

    async def close(self) -> None:
        self._closed = True
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            with contextlib.suppress(BaseException):
                await self._heartbeat_task
            self._heartbeat_task = None
        if self._reader is not None:
            self._reader.cancel()
            with contextlib.suppress(BaseException):
                await self._reader
            self._reader = None
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
            self._ws = None
        self._fail_all(BridgeError("连接已断开"))

    def _fail_all(self, exc: Exception) -> None:
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(exc)
        self._pending.clear()
        for queue in list(self._streams.values()):
            queue.put_nowait(exc)
        self._streams.clear()
        if self._hello is not None and not self._hello.done():
            self._hello.set_exception(exc)

    def _instance_id(self) -> str:
        return instance_id()

    # ------------------------------------------------------------------
    # 发送
    # ------------------------------------------------------------------

    async def _send(self, frame: dict[str, Any]) -> None:
        if self._ws is None:
            raise BridgeError("连接尚未建立")
        text = protocol.encode_frame(frame)
        async with self._send_lock:
            await self._ws.send(text)

    # ------------------------------------------------------------------
    # 接收
    # ------------------------------------------------------------------

    async def _read_loop(self) -> None:
        try:
            while True:
                raw = await self._ws.recv()
                frame = protocol.decode_frame(raw)
                if self._on_frame is not None:
                    self._on_frame(frame)
                self._handle(frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 对端断开 / 帧非法：都按连接失效处理
            logger.info("bridge client read loop ended: %s", exc)
        finally:
            self._fail_all(BridgeError("与对端的连接已断开"))

    def _handle(self, frame: dict[str, Any]) -> None:
        kind = frame.get("type")
        if kind in {protocol.HELLO_ACK, protocol.HELLO_ERROR}:
            if self._hello is not None and not self._hello.done():
                self._hello.set_result(frame)
            return
        if kind == protocol.PING:
            asyncio.create_task(self._safe_pong(frame))  # noqa: RUF006 - 心跳失败无所谓
            return
        if kind == protocol.PONG:
            sent_at = frame.get("ts")
            if isinstance(sent_at, int | float):
                self.latency_ms = max(0, int((time.time() - sent_at) * 1000))
            return
        request_id = str(frame.get("request_id") or "")
        if not request_id:
            return
        if kind == protocol.TUNNEL_RESPONSE:
            future = self._pending.pop(request_id, None)
            if future is not None and not future.done():
                future.set_result(frame)
            return
        if kind == protocol.STREAM_START:
            queue = self._streams.get(request_id)
            if queue is not None:
                queue.put_nowait(("start", frame))
            return
        if kind == protocol.STREAM_CHUNK:
            queue = self._streams.get(request_id)
            if queue is not None:
                queue.put_nowait(protocol.decode_body(frame.get("data")))
            return
        if kind == protocol.STREAM_END:
            queue = self._streams.pop(request_id, None)
            if queue is not None:
                error = frame.get("error")
                if error:
                    queue.put_nowait(BridgeError(str(error)))
                queue.put_nowait(None)

    async def _safe_pong(self, frame: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            await self._send({"type": protocol.PONG, "ts": frame.get("ts")})

    # ------------------------------------------------------------------
    # 请求
    # ------------------------------------------------------------------

    async def request(
        self,
        method: str,
        path: str,
        *,
        query: str = "",
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        timeout: float | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        if not self._bucket.take():
            raise BridgeRateLimited("该连接超过每秒请求上限，请稍后重试")
        request_id = uuid4().hex
        frame = protocol.request_frame(
            request_id=request_id,
            method=method,
            path=path,
            query=query,
            headers=protocol.filtered_request_headers(headers),
            body=body,
        )
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        async with self._semaphore:
            try:
                await self._send(frame)
            except Exception:
                self._pending.pop(request_id, None)
                raise
            try:
                response = await asyncio.wait_for(
                    future,
                    timeout=timeout or float(settings.bridge_request_timeout_seconds),
                )
            except TimeoutError as exc:
                self._pending.pop(request_id, None)
                raise BridgeError("对端响应超时") from exc
            finally:
                self._pending.pop(request_id, None)
        body_bytes = protocol.decode_body(response.get("body"))
        status = int(response.get("status") or 502)
        return status, dict(response.get("headers") or {}), body_bytes

    async def open_stream(
        self,
        method: str,
        path: str,
        *,
        query: str = "",
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        timeout: float | None = None,
    ) -> StreamHandle:
        if not self._bucket.take():
            raise BridgeRateLimited("该连接超过每秒请求上限，请稍后重试")
        request_id = uuid4().hex
        frame = protocol.request_frame(
            request_id=request_id,
            method=method,
            path=path,
            query=query,
            headers=protocol.filtered_request_headers(headers),
            body=body,
        )
        queue: asyncio.Queue = asyncio.Queue()
        self._streams[request_id] = queue
        await self._send(frame)
        try:
            first = await asyncio.wait_for(
                queue.get(), timeout=timeout or float(settings.bridge_request_timeout_seconds)
            )
        except TimeoutError as exc:
            self._streams.pop(request_id, None)
            raise BridgeError("对端流式响应超时") from exc
        if isinstance(first, Exception):
            self._streams.pop(request_id, None)
            raise first
        if not isinstance(first, tuple) or first[0] != "start":
            self._streams.pop(request_id, None)
            raise BridgeError("对端没有返回 stream_start")
        start = first[1]
        return StreamHandle(
            status=int(start.get("status") or 502),
            headers=dict(start.get("headers") or {}),
            queue=queue,
        )

    # ------------------------------------------------------------------
    # 便捷封装
    # ------------------------------------------------------------------

    async def json_request(self, method: str, path: str, **kwargs) -> tuple[int, Any]:
        status, headers, body = await self.request(method, path, **kwargs)
        if not body:
            return status, None
        try:
            return status, json.loads(body)
        except json.JSONDecodeError:
            return status, body.decode("utf-8", "replace")
