"""实例互联（Bridge）的 HTTP 管理面与隧道端点。

两个面：

- **管理面**（`/api/v1/bridge/connections*`）：建连 / 列表 / 测试 / 断开 /
  远程 Agent 与消息的转发。需要本端身份；建连与断开是凭据级动作，只给 admin。
- **隧道面**（`WS /api/v1/bridge/ws`）：**对端**连进来的入口。用对端管理员签发
  的 API Key 完成握手，然后为这条连接现建一个 developer 身份；所有隧道请求
  都以该身份走本进程的 ASGI 应用。

隧道面永远不读取 `Authorization`：帧里没有它，入口处直接丢弃。见
`docs/features/integrations/instance-bridge.md` §4.2 / §4.3。
"""

from __future__ import annotations

import contextlib
import logging

from fastapi import APIRouter, Depends, Query, Request, Response, WebSocket, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_KEYS, Principal
from app.db.session import get_db
from app.models.entities import BridgeConnection
from app.schemas.bridge_dto import (
    BridgeAgentGroup,
    BridgeConnectionCreate,
    BridgeConnectionRead,
    BridgeTestResult,
)
from app.services.bridge import service, tunnel
from app.services.bridge.client import BridgeError
from app.services.bridge.manager import get_bridge_manager
from app.services.identity.ws_auth import (
    WS_CLOSE_FORBIDDEN,
    WS_CLOSE_POLICY,
    authenticate_ws,
    origin_allowed,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["bridge"])

_MAX_BODY_BYTES = 1024 * 1024


# ---------------------------------------------------------------------------
# 公共
# ---------------------------------------------------------------------------


def _ensure_enabled() -> None:
    if not settings.bridge_enabled:
        raise AppError(
            ErrorCode.FORBIDDEN,
            "实例互联未开启（BRIDGE_ENABLED=false）",
            status_code=403,
        )


def _resolve(db: Session, ident: str) -> BridgeConnection:
    record = db.get(BridgeConnection, ident)
    if record is None:
        record = service.get_by_connection_id(db, ident)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "Bridge 连接不存在", status_code=404)
    return record


def _passthrough(status_code: int, headers: dict[str, str], body: bytes) -> Response:
    media_type = headers.get("content-type") or "application/json"
    return Response(content=body, status_code=status_code, media_type=media_type)


async def _proxy(
    record: BridgeConnection,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    manager = get_bridge_manager()
    try:
        return await manager.request(record.connection_id, method, path, headers=headers, body=body)
    except BridgeError as exc:
        raise AppError(ErrorCode.BRIDGE_UNAVAILABLE, str(exc), status_code=503) from exc


async def _read_body(request: Request) -> bytes:
    body = await request.body()
    if len(body) > _MAX_BODY_BYTES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "请求体过大", status_code=413)
    return body


# ---------------------------------------------------------------------------
# 连接管理
# ---------------------------------------------------------------------------


@router.post(
    "/bridge/connections",
    response_model=BridgeConnectionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_connection(
    payload: BridgeConnectionCreate,
    principal: Principal = Depends(require_permission(WRITE_KEYS)),
    db: Session = Depends(get_db),
) -> BridgeConnectionRead:
    _ensure_enabled()
    record, secret = service.create_outbound(
        db,
        principal,
        name=payload.name,
        base_url=payload.base_url,
        api_key=payload.api_key,
    )
    manager = get_bridge_manager()
    try:
        await manager.start_connection(record, secret)
    except BridgeError as exc:
        service.mark_status(db, record, status=service.STATUS_ERROR, error=str(exc))
        raise AppError(ErrorCode.BRIDGE_UNAVAILABLE, f"建连失败：{exc}", status_code=502) from exc
    db.refresh(record)
    return service.connection_read(record, connected=manager.is_connected(record.connection_id))


@router.get("/bridge/connections", response_model=list[BridgeConnectionRead])
async def list_connections(
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> list[BridgeConnectionRead]:
    _ensure_enabled()
    manager = get_bridge_manager()
    records = service.list_connections(db)
    return [
        service.connection_read(record, connected=manager.is_connected(record.connection_id)) for record in records
    ]


@router.delete("/bridge/connections/{connection_ident}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    connection_ident: str,
    principal: Principal = Depends(require_permission(WRITE_KEYS)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    await get_bridge_manager().stop_connection(record.connection_id, update_status=False)
    service.delete_connection(db, principal, record.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/bridge/connections/{connection_ident}/test", response_model=BridgeTestResult)
async def test_connection(
    connection_ident: str,
    principal: Principal = Depends(require_permission(WRITE_KEYS)),
    db: Session = Depends(get_db),
) -> BridgeTestResult:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    manager = get_bridge_manager()
    if not manager.is_connected(record.connection_id):
        try:
            await manager.start_connection(record, service.peer_secret(record))
        except BridgeError as exc:
            service.mark_status(db, record, status=service.STATUS_ERROR, error=str(exc))
            raise AppError(ErrorCode.BRIDGE_UNAVAILABLE, f"连接失败：{exc}", status_code=502) from exc
    code, _, body = await manager.request(record.connection_id, "GET", "/api/v1/agents")
    db.refresh(record)
    if code != 200:
        return BridgeTestResult(
            ok=False,
            connection_id=record.connection_id,
            peer_instance_id=record.peer_instance_id,
            detail=f"对端返回 {code}",
        )
    return BridgeTestResult(
        ok=True,
        connection_id=record.connection_id,
        peer_instance_id=record.peer_instance_id,
        agents=len(service.extract_items(body)),
    )


# ---------------------------------------------------------------------------
# 远程 Agent 与消息转发
# ---------------------------------------------------------------------------


@router.get("/bridge/agents", response_model=list[BridgeAgentGroup])
async def list_remote_agents(
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> list[BridgeAgentGroup]:
    _ensure_enabled()
    manager = get_bridge_manager()
    groups: list[BridgeAgentGroup] = []
    for record in service.list_connections(db, direction=service.DIRECTION_OUTBOUND):
        if not manager.is_connected(record.connection_id):
            groups.append(
                BridgeAgentGroup(
                    connection_id=record.connection_id,
                    connection_name=record.name,
                    peer_instance_id=record.peer_instance_id,
                    connected=False,
                    error="连接未建立",
                )
            )
            continue
        try:
            code, _, body = await manager.request(record.connection_id, "GET", "/api/v1/agents")
        except BridgeError as exc:
            groups.append(
                BridgeAgentGroup(
                    connection_id=record.connection_id,
                    connection_name=record.name,
                    peer_instance_id=record.peer_instance_id,
                    connected=False,
                    error=str(exc),
                )
            )
            continue
        group = service.agent_group(record, body if code == 200 else b"[]", connected=True)
        if code != 200:
            group.error = f"对端返回 {code}"
        groups.append(group)
    return groups


@router.get("/bridge/connections/{connection_ident}/agents")
async def list_connection_agents(
    connection_ident: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    code, headers, body = await _proxy(record, "GET", "/api/v1/agents")
    return _passthrough(code, headers, body)


@router.get("/bridge/connections/{connection_ident}/agents/{agent_id}")
async def get_connection_agent(
    connection_ident: str,
    agent_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    code, headers, body = await _proxy(record, "GET", f"/api/v1/agents/{agent_id}")
    return _passthrough(code, headers, body)


@router.get("/bridge/connections/{connection_ident}/conversations/{conversation_id}/messages")
async def list_remote_messages(
    connection_ident: str,
    conversation_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    code, headers, body = await _proxy(record, "GET", f"/api/v1/conversations/{conversation_id}/messages")
    return _passthrough(code, headers, body)


@router.post("/bridge/connections/{connection_ident}/conversations/{conversation_id}/messages")
async def send_remote_message(
    connection_ident: str,
    conversation_id: str,
    request: Request,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    body = await _read_body(request)
    code, headers, payload = await _proxy(
        record,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages",
        headers={"content-type": "application/json"},
        body=body,
    )
    return _passthrough(code, headers, payload)


@router.post("/bridge/connections/{connection_ident}/conversations/{conversation_id}/messages/stream")
async def stream_remote_message(
    connection_ident: str,
    conversation_id: str,
    request: Request,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    body = await _read_body(request)
    manager = get_bridge_manager()
    handle = await manager.open_stream(
        record.connection_id,
        "POST",
        f"/api/v1/conversations/{conversation_id}/messages/stream",
        headers={"content-type": "application/json", "accept": "text/event-stream"},
        body=body,
    )
    if handle.status >= 400:
        chunks = b"".join([chunk async for chunk in handle.chunks()])
        return _passthrough(handle.status, handle.headers, chunks)

    async def forward():
        async for chunk in handle.chunks():
            yield chunk

    return StreamingResponse(
        forward(),
        status_code=handle.status,
        media_type=handle.headers.get("content-type", "text/event-stream"),
    )


@router.get("/bridge/connections/{connection_ident}/runs/{run_id}")
async def get_remote_run(
    connection_ident: str,
    run_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    code, headers, body = await _proxy(record, "GET", f"/api/v1/runs/{run_id}")
    return _passthrough(code, headers, body)


@router.get("/bridge/connections/{connection_ident}/runs/{run_id}/events")
async def get_remote_run_events(
    connection_ident: str,
    run_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> Response:
    _ensure_enabled()
    record = _resolve(db, connection_ident)
    code, headers, body = await _proxy(record, "GET", f"/api/v1/runs/{run_id}/events")
    return _passthrough(code, headers, body)


# ---------------------------------------------------------------------------
# 隧道端点（对端连进来）
# ---------------------------------------------------------------------------


@router.websocket("/bridge/ws")
async def bridge_ws(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> None:
    """对端连进来的隧道入口：只做四道门，其余交给 `services.bridge.tunnel`。"""
    if not settings.bridge_enabled:
        with contextlib.suppress(Exception):
            await websocket.close(code=WS_CLOSE_POLICY, reason="bridge disabled")
        return
    if not origin_allowed(websocket.headers.get("origin")):
        with contextlib.suppress(Exception):
            await websocket.close(code=WS_CLOSE_POLICY, reason="origin not allowed")
        return
    try:
        principal = await authenticate_ws(token, db)
    except AppError:
        with contextlib.suppress(Exception):
            await websocket.close(code=WS_CLOSE_POLICY, reason="unauthorized")
        return
    # 配对密钥必须是 admin：派生的 developer 身份不能高于出示密钥的人。
    if principal.role != "admin":
        with contextlib.suppress(Exception):
            await websocket.close(code=WS_CLOSE_FORBIDDEN, reason="admin key required")
        return
    await tunnel.serve_connection(websocket, principal=principal, db=db)
