"""隧道端点（inbound）的运行时：握手、身份、逐帧派发、断开清理。

从 `api/v1/integrations/bridge.py` 抽出来，是因为这一块有状态且逻辑长
（ASGI 派发、流式、并发闸门、审计），放在路由模块里会把端点文件撑过仓库
400 行的约定；路由层只保留「开关 / Origin / 鉴权 / 角色」四道门。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import Principal
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import BridgeConnection, now_utc
from app.services.audit.service import AuditService
from app.services.bridge import policy, protocol, service
from app.services.bridge.dispatch import iter_dispatch
from app.services.bridge.identity import disable_identity, ensure_identity
from app.services.bridge.ratelimit import TokenBucket
from app.services.identity.ws_auth import WS_CLOSE_POLICY, WS_CLOSE_RATE_LIMITED

logger = logging.getLogger(__name__)


class Tunnel:
    """一条入站连接的运行时状态。"""

    def __init__(self, websocket: Any, *, connection_id: str, tenant_id: str, raw_key: str, app: Any) -> None:
        self.websocket = websocket
        self.connection_id = connection_id
        self.tenant_id = tenant_id
        self.raw_key = raw_key
        self.app = app
        self.send_lock = asyncio.Lock()
        self.semaphore = asyncio.Semaphore(max(1, int(settings.bridge_max_concurrent)))
        # 按连接限流：连续超限到阈值就断开，让对端退避重连（这是设计稿 §4.6 的口径）。
        self.bucket = TokenBucket(
            rate=float(settings.bridge_qps),
            burst=float(settings.bridge_qps_burst or settings.bridge_qps),
        )
        self.strikes = 0
        self.tasks: set[asyncio.Task] = set()
        self.closed = False

    async def send(self, frame: dict) -> bool:
        if self.closed:
            return False
        try:
            text = protocol.encode_frame(frame)
        except protocol.FrameTooLarge:
            logger.warning("bridge outbound frame too large")
            return False
        async with self.send_lock:
            try:
                await self.websocket.send_text(text)
            except Exception:
                self.closed = True
                return False
        return True

    def spawn(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def drain(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        for task in list(self.tasks):
            with contextlib.suppress(BaseException):
                await task


async def handle_request(tunnel: Tunnel, frame: dict) -> None:
    request_id = str(frame.get("request_id") or "")
    method = str(frame.get("method") or "GET").upper()
    started = time.monotonic()
    status_code = 502
    if not request_id:
        return
    async with tunnel.semaphore:
        try:
            path = policy.check(method, str(frame.get("path") or ""))
        except policy.TunnelDenied:
            await tunnel.send(
                protocol.response_frame(
                    request_id=request_id,
                    status=403,
                    headers={"content-type": "application/json"},
                    body=b'{"code":"bridge_tunnel_denied","message":"path not allowed"}',
                )
            )
            audit(tunnel, method, str(frame.get("path") or ""), 403, started)
            return

        try:
            body = protocol.decode_body(frame.get("body"))
        except ValueError:
            await tunnel.send(
                protocol.response_frame(
                    request_id=request_id,
                    status=400,
                    headers={"content-type": "application/json"},
                    body=b'{"code":"validation_error","message":"bad body encoding"}',
                )
            )
            return
        if len(body) > int(settings.bridge_max_frame_bytes):
            await tunnel.send(protocol.response_frame(request_id=request_id, status=413))
            audit(tunnel, method, path, 413, started)
            return

        headers = protocol.filtered_request_headers(frame.get("headers"))
        # 隧道身份 = 这条连接的 developer 密钥；永远不转发对端带来的 Authorization。
        headers["authorization"] = f"Bearer {tunnel.raw_key}"
        headers.setdefault("accept", "application/json")

        events = iter_dispatch(
            tunnel.app,
            method=method,
            path=path,
            query_string=str(frame.get("query") or ""),
            headers=headers,
            body=body,
        )
        start_event: dict | None = None
        buffered = bytearray()
        streaming = False
        error_text: str | None = None
        async for event in events:
            kind = event["event"]
            if kind == "start":
                start_event = event
                status_code = int(event["status"])
                content_type = header_value(event["headers"], "content-type")
                streaming = "text/event-stream" in content_type
                if streaming:
                    await tunnel.send(
                        {
                            "type": protocol.STREAM_START,
                            "request_id": request_id,
                            "status": status_code,
                            "headers": protocol.filtered_response_headers(event["headers"]),
                        }
                    )
            elif kind == "chunk":
                if streaming:
                    await tunnel.send(
                        {
                            "type": protocol.STREAM_CHUNK,
                            "request_id": request_id,
                            "data": protocol.encode_body(event["data"]),
                        }
                    )
                else:
                    buffered.extend(event["data"])
                    if len(buffered) > int(settings.bridge_max_frame_bytes):
                        # 不分片：超限就截断成 502，让调用方看到明确的失败。
                        # 必须同时改 status_code——否则下面会按 start 事件里的 200
                        # 把**截断过的**响应体当成完整响应发回去，调用方无从察觉。
                        error_text = "响应体超过单帧上限"
                        status_code = 502
                        break
            elif kind == "error":
                error_text = str(event.get("message") or "dispatch failed")

        if streaming:
            await tunnel.send(
                {
                    "type": protocol.STREAM_END,
                    "request_id": request_id,
                    "error": error_text,
                }
            )
        elif error_text and start_event is None:
            status_code = 502
            await tunnel.send(
                protocol.response_frame(
                    request_id=request_id,
                    status=502,
                    headers={"content-type": "application/json"},
                    body=b'{"code":"bridge_error","message":"peer dispatch failed"}',
                )
            )
        else:
            await tunnel.send(
                protocol.response_frame(
                    request_id=request_id,
                    status=status_code,
                    headers=protocol.filtered_response_headers(start_event["headers"] if start_event else []),
                    body=bytes(buffered),
                )
            )
        audit(tunnel, method, path, status_code, started)


def header_value(headers: list[tuple[bytes, bytes]], name: str) -> str:
    for key, value in headers:
        if key.decode("latin-1").lower() == name:
            return value.decode("latin-1")
    return ""


def audit(tunnel: Tunnel, method: str, path: str, status_code: int, started: float) -> None:
    """每次隧道调用写一条审计：只记方法与路径，不记 body。"""
    try:
        with SessionLocal() as db:
            token = set_tenant(tunnel.tenant_id)
            try:
                AuditService(db).record(
                    action="bridge.tunnel",
                    actor=f"bridge:{tunnel.connection_id}",
                    resource=f"{method} {path}"[:300],
                    decision=str(status_code),
                    detail={"status": status_code, "duration_ms": int((time.monotonic() - started) * 1000)},
                )
                db.commit()
            finally:
                reset_tenant(token)
    except Exception:  # 审计失败不能把隧道打断
        logger.warning("bridge tunnel audit failed", exc_info=True)


def upsert_inbound(
    db: Session,
    *,
    tenant_id: str,
    connection_id: str,
    peer_base_url: str,
    peer_instance_id: str,
    capabilities: list,
) -> BridgeConnection:
    record = service.get_by_connection_id(db, connection_id)
    if record is None:
        record = BridgeConnection(
            tenant_id=tenant_id,
            connection_id=connection_id,
            name=f"inbound {peer_instance_id or connection_id[:8]}",
            peer_base_url=peer_base_url[:500],
            peer_instance_id=peer_instance_id[:120],
            direction=service.DIRECTION_INBOUND,
            status=service.STATUS_CONNECTED,
            capabilities=capabilities,
        )
        db.add(record)
    else:
        record.status = service.STATUS_CONNECTED
        record.peer_base_url = peer_base_url[:500]
        record.peer_instance_id = peer_instance_id[:120]
        record.capabilities = capabilities
        record.last_error = None
    db.commit()
    db.refresh(record)
    return record


async def _read_hello(websocket: Any) -> dict | None:
    try:
        hello = protocol.decode_frame(await asyncio.wait_for(websocket.receive_text(), timeout=15.0))
    except Exception:
        return None
    if hello.get("type") != protocol.HELLO:
        return None
    return hello


async def serve_connection(websocket: Any, *, principal: Principal, db: Session) -> None:
    """握手 → 建身份 → 收帧 → 断开清理。路由层负责开关/Origin/鉴权/角色四道门。"""
    await websocket.accept()
    hello = await _read_hello(websocket)
    if hello is None:
        with contextlib.suppress(Exception):
            await websocket.close(code=WS_CLOSE_POLICY, reason="hello required")
        return
    if int(hello.get("protocol") or 0) != protocol.PROTOCOL_VERSION:
        await websocket.send_text(
            protocol.encode_frame({"type": protocol.HELLO_ERROR, "reason": "protocol version mismatch"})
        )
        await websocket.close(code=WS_CLOSE_POLICY, reason="protocol mismatch")
        return

    connection_id = str(hello.get("connection_id") or "").strip()
    if not connection_id or len(connection_id) > 64 or not connection_id.isalnum():
        await websocket.close(code=WS_CLOSE_POLICY, reason="bad connection id")
        return

    peer_instance_id = str(hello.get("instance_id") or "")[:120]
    # 对端可控字段：只保留字符串能力名，避免把任意 JSON 塞进声明为 list[str] 的列。
    raw_capabilities = hello.get("capabilities")
    capabilities = (
        [item for item in raw_capabilities if isinstance(item, str)] if isinstance(raw_capabilities, list) else []
    )
    peer_base_url = str(hello.get("peer_base_url") or "")

    try:
        user, raw_key = ensure_identity(
            db,
            connection_id=connection_id,
            display_name=f"Bridge {peer_instance_id or connection_id[:8]}",
        )
        upsert_inbound(
            db,
            tenant_id=principal.tenant_id,
            connection_id=connection_id,
            peer_base_url=peer_base_url,
            peer_instance_id=peer_instance_id,
            capabilities=capabilities,
        )
        AuditService(db).record(
            action="bridge.connect",
            actor=f"key:{principal.key_id}",
            resource=f"bridge:{connection_id}",
            detail={"direction": service.DIRECTION_INBOUND, "peer_instance_id": peer_instance_id},
        )
        db.commit()
    except Exception:
        logger.warning("bridge inbound setup failed", exc_info=True)
        await websocket.close(code=WS_CLOSE_POLICY, reason="setup failed")
        return

    app = getattr(websocket, "app", None) or websocket.scope.get("app")
    tunnel = Tunnel(
        websocket,
        connection_id=connection_id,
        tenant_id=principal.tenant_id,
        raw_key=raw_key,
        app=app,
    )
    ack = protocol.hello_ack(hello, instance_id=service.instance_id(), peer_user_id=user.id)
    ack["capabilities"] = ["agents", "conversations", "messages", "runs", "artifacts"]
    await tunnel.send(ack)

    try:
        while True:
            try:
                text = await asyncio.wait_for(
                    websocket.receive_text(), timeout=float(settings.bridge_heartbeat_seconds) * 2
                )
            except TimeoutError:
                # 单侧静默超过两个心跳：判死，让对端重连。
                break
            try:
                frame = protocol.decode_frame(text)
            except (ValueError, protocol.FrameTooLarge):
                continue
            kind = frame.get("type")
            if kind == protocol.PING:
                await tunnel.send({"type": protocol.PONG, "ts": frame.get("ts")})
                _touch(tunnel)
            elif kind == protocol.TUNNEL_REQUEST:
                if not tunnel.bucket.take():
                    tunnel.strikes += 1
                    await tunnel.send(
                        protocol.response_frame(
                            request_id=str(frame.get("request_id") or ""),
                            status=429,
                            headers={"content-type": "application/json"},
                            body=b'{"code":"rate_limited","message":"bridge qps exceeded"}',
                        )
                    )
                    limit = int(settings.bridge_rate_limit_strikes)
                    if limit > 0 and tunnel.strikes >= limit:
                        # 连续超限：断开让对端退避重连，而不是继续互相打。
                        logger.warning("bridge rate limit strikes reached, closing %s", connection_id)
                        tunnel.closed = True
                        await websocket.close(code=WS_CLOSE_RATE_LIMITED, reason="rate limited")
                        break
                    continue
                tunnel.strikes = 0
                tunnel.spawn(handle_request(tunnel, frame))
            # 其它帧（含重复 hello）一律忽略：握手后不该再出现。
    except Exception:
        logger.info("bridge inbound loop ended", exc_info=True)
    finally:
        tunnel.closed = True
        await tunnel.drain()
        with contextlib.suppress(Exception):
            await websocket.close()
        _cleanup(principal.tenant_id, connection_id)


def _touch(tunnel: Tunnel) -> None:
    """心跳即「对端还在」：刷新 `last_seen_at`，供连接页展示在线状态。

    失败只记 debug——心跳写库失败不该把连接拖死。
    """
    try:
        with SessionLocal() as db:
            token = set_tenant(tunnel.tenant_id)
            try:
                record = service.get_by_connection_id(db, tunnel.connection_id)
                if record is not None:
                    record.last_seen_at = now_utc()
                    db.commit()
            finally:
                reset_tenant(token)
    except Exception:
        logger.debug("bridge last_seen update failed", exc_info=True)


def _cleanup(tenant_id: str, connection_id: str) -> None:
    """断开即回收身份：删掉这条连接的密钥（用户保留，审计还要引用）。"""
    try:
        with SessionLocal() as fresh:
            token = set_tenant(tenant_id)
            try:
                disable_identity(fresh, connection_id=connection_id)
                record = service.get_by_connection_id(fresh, connection_id)
                if record is not None:
                    service.mark_status(fresh, record, status=service.STATUS_DISCONNECTED)
            finally:
                reset_tenant(token)
    except Exception:
        logger.warning("bridge inbound cleanup failed", exc_info=True)
