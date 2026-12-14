"""Bridge 两个路由模块（连接管理 / 远程审批）共用的薄助手。"""

from __future__ import annotations

from fastapi import Request, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import BridgeConnection
from app.services.bridge import service
from app.services.bridge.client import BridgeError, BridgeRateLimited
from app.services.bridge.manager import get_bridge_manager

MAX_BODY_BYTES = 1024 * 1024


def ensure_enabled() -> None:
    if not settings.bridge_enabled:
        raise AppError(
            ErrorCode.FORBIDDEN,
            "实例互联未开启（BRIDGE_ENABLED=false）",
            status_code=403,
        )


def resolve(db: Session, ident: str) -> BridgeConnection:
    record = db.get(BridgeConnection, ident)
    if record is None:
        record = service.get_by_connection_id(db, ident)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "Bridge 连接不存在", status_code=404)
    return record


def passthrough(status_code: int, headers: dict[str, str], body: bytes) -> Response:
    media_type = headers.get("content-type") or "application/json"
    return Response(content=body, status_code=status_code, media_type=media_type)


async def proxy(
    record: BridgeConnection,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    query: str = "",
) -> tuple[int, dict[str, str], bytes]:
    manager = get_bridge_manager()
    try:
        return await manager.request(
            record.connection_id, method, path, headers=headers, body=body, query=query
        )
    except BridgeRateLimited as exc:
        raise AppError(ErrorCode.RATE_LIMITED, str(exc), status_code=429) from exc
    except BridgeError as exc:
        raise AppError(ErrorCode.BRIDGE_UNAVAILABLE, str(exc), status_code=503) from exc


async def read_body(request: Request) -> bytes:
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "请求体过大", status_code=413)
    return body
