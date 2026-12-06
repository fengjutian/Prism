"""Bridge 连接的持久化与建连前的校验。

这一层只管「配置与状态」：URL 合法性、密钥加密落库、连接行读写、审计。
真正的 WS 生命周期在 `manager.py` / `client.py`，对端派发在 `dispatch.py`。
"""

from __future__ import annotations

import hashlib
import json
import platform
import socket
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.models.entities import BridgeConnection, now_utc
from app.schemas.bridge_dto import BridgeAgentGroup, BridgeAgentRead, BridgeConnectionRead
from app.services.audit.service import AuditService
from app.services.governance.secrets import decrypt_for_aad, encrypt_for_aad

BRIDGE_PATH = "/api/v1/bridge/ws"

STATUS_CONNECTING = "connecting"
STATUS_CONNECTED = "connected"
STATUS_DISCONNECTED = "disconnected"
STATUS_ERROR = "error"

DIRECTION_OUTBOUND = "outbound"
DIRECTION_INBOUND = "inbound"


def instance_id() -> str:
    """本实例标识：优先显式配置，否则按「应用名 + 主机名」推导（重启不变）。"""
    if settings.bridge_instance_id:
        return settings.bridge_instance_id[:120]
    seed = f"{settings.app_name}|{socket.gethostname()}|{platform.node()}"
    return "inst_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def new_connection_id() -> str:
    return uuid4().hex


def secret_aad(tenant_id: str, connection_id: str) -> bytes:
    """密钥密文的 AAD：把密文钉死在「这个租户的这条连接」上。

    少了它，把 A 租户的密文行原样拷到 B 租户会被解出来——AAD 不匹配就会抛。
    """
    return f"bridge:{tenant_id}:{connection_id}".encode()


def normalize_peer_url(raw: str) -> str:
    """校验并归一化对端地址。只收 http(s)，默认只收 https。"""
    text = (raw or "").strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "对端地址不能为空", status_code=422)
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"}:
        raise AppError(ErrorCode.VALIDATION_ERROR, "对端地址必须是 http(s) URL", status_code=422)
    if not parsed.netloc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "对端地址缺少主机名", status_code=422)
    if parsed.scheme == "http" and not settings.bridge_allow_insecure:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "对端地址必须使用 https（如确为内网测试，显式设置 BRIDGE_ALLOW_INSECURE=true）",
            status_code=422,
        )
    # 去掉 path/query/fragment：连接只认 origin，路径由协议固定。
    return urlunparse((parsed.scheme, parsed.netloc, "", "", "", "")).rstrip("/")


def websocket_url(base_url: str, token: str) -> str:
    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}{BRIDGE_PATH}?token={token}"


def list_connections(db: Session, *, direction: str | None = None) -> list[BridgeConnection]:
    statement = select(BridgeConnection).order_by(BridgeConnection.created_at.desc())
    if direction:
        statement = statement.where(BridgeConnection.direction == direction)
    return list(db.scalars(statement).all())


def get_connection(db: Session, connection_pk: str) -> BridgeConnection:
    record = db.get(BridgeConnection, connection_pk)
    if record is None:
        raise AppError(ErrorCode.NOT_FOUND, "Bridge 连接不存在", status_code=404)
    return record


def get_by_connection_id(db: Session, connection_id: str) -> BridgeConnection | None:
    return db.scalar(select(BridgeConnection).where(BridgeConnection.connection_id == connection_id))


def create_outbound(
    db: Session,
    principal: Principal,
    *,
    name: str,
    base_url: str,
    api_key: str,
) -> tuple[BridgeConnection, str]:
    """建一条出站连接（不立即建连，由调用方决定是否现在连）。"""
    if not settings.bridge_enabled:
        raise AppError(ErrorCode.FORBIDDEN, "实例互联未开启（BRIDGE_ENABLED=false）", status_code=403)
    normalized = normalize_peer_url(base_url)
    secret = (api_key or "").strip()
    if not secret:
        raise AppError(ErrorCode.VALIDATION_ERROR, "缺少对端签发的 API Key", status_code=422)
    if len(secret) > 500:
        raise AppError(ErrorCode.VALIDATION_ERROR, "API Key 过长", status_code=422)

    active = list(
        db.scalars(select(BridgeConnection).where(BridgeConnection.direction == DIRECTION_OUTBOUND)).all()
    )
    if len(active) >= max(1, int(settings.bridge_max_connections)):
        raise AppError(
            ErrorCode.CONFLICT,
            f"已达到出站连接上限（{settings.bridge_max_connections}）",
            status_code=409,
        )

    connection_id = new_connection_id()
    record = BridgeConnection(
        tenant_id=principal.tenant_id,
        connection_id=connection_id,
        name=(name or base_url)[:120],
        owner_user_id=principal.user_id,
        peer_base_url=normalized,
        direction=DIRECTION_OUTBOUND,
        status=STATUS_DISCONNECTED,
        secret_ct=encrypt_for_aad(secret, secret_aad(principal.tenant_id, connection_id)),
        capabilities=[],
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    AuditService(db).record(
        action="bridge.connect",
        actor=_actor(principal),
        resource=f"bridge:{connection_id}",
        detail={"peer": normalized, "direction": DIRECTION_OUTBOUND},
    )
    db.commit()
    return record, secret


def delete_connection(db: Session, principal: Principal, connection_pk: str) -> None:
    record = get_connection(db, connection_pk)
    if record.direction == DIRECTION_OUTBOUND:
        AuditService(db).record(
            action="bridge.disconnect",
            actor=_actor(principal),
            resource=f"bridge:{record.connection_id}",
            detail={"peer": record.peer_base_url},
        )
    db.delete(record)
    db.commit()


def peer_secret(record: BridgeConnection) -> str:
    if not record.secret_ct:
        raise AppError(ErrorCode.VALIDATION_ERROR, "该连接没有保存凭据", status_code=422)
    return decrypt_for_aad(
        record.secret_ct,
        secret_aad(record.tenant_id, record.connection_id),
        label="bridge secret",
    )


def mark_status(
    db: Session,
    record: BridgeConnection,
    *,
    status: str,
    error: str | None = None,
    peer_instance_id: str | None = None,
    capabilities: list[str] | None = None,
) -> None:
    record.status = status
    record.last_error = (error or "")[:300] or None
    if peer_instance_id:
        record.peer_instance_id = peer_instance_id[:120]
    if capabilities is not None:
        record.capabilities = capabilities
    if status == STATUS_CONNECTED:
        record.last_seen_at = now_utc()
    db.commit()


def _actor(principal: Principal) -> str:
    if principal.is_anonymous:
        return "anonymous"
    return f"key:{principal.key_id}"


def connection_read(
    record: BridgeConnection, *, connected: bool, latency_ms: int | None = None
) -> BridgeConnectionRead:
    """对外投影。**不包含** `secret_ct`：凭据只进不出。"""
    return BridgeConnectionRead(
        id=record.id,
        connection_id=record.connection_id,
        name=record.name,
        peer_base_url=record.peer_base_url,
        peer_instance_id=record.peer_instance_id,
        direction=record.direction,
        status=record.status,
        last_error=record.last_error,
        # 历史行里可能存过非字符串（校验之前写入的），投影时统一收敛。
        capabilities=[str(item) for item in (record.capabilities or [])],
        connected=connected,
        latency_ms=latency_ms,
        agent_prefix=f"bridge:{record.connection_id}:",
        created_at=record.created_at,
        last_seen_at=record.last_seen_at,
    )


def extract_items(body: bytes) -> list:
    """从对端的分页/列表响应里取条目。对端结构变了就退化成空列表，不抛。"""
    try:
        data = json.loads(body or b"null")
    except json.JSONDecodeError:
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data["items"]
    return []


def agent_group(record: BridgeConnection, body: bytes, *, connected: bool) -> BridgeAgentGroup:
    """把对端的 Agent 列表投影成本地的「远程 Agent」分组。

    id 形如 `bridge:{connection_id}:{agent_id}`：连接断开后这串 id 立刻失效，
    不需要额外清理本地状态。
    """
    agents: list[BridgeAgentRead] = []
    for item in extract_items(body):
        if not isinstance(item, dict):
            continue
        remote_id = str(item.get("id") or "")
        if not remote_id:
            continue
        agents.append(
            BridgeAgentRead(
                id=f"bridge:{record.connection_id}:{remote_id}",
                remote_id=remote_id,
                connection_id=record.connection_id,
                connection_name=record.name,
                peer_instance_id=record.peer_instance_id,
                name=str(item.get("name") or ""),
                description=item.get("description"),
                model=str(item.get("model") or ""),
            )
        )
    return BridgeAgentGroup(
        connection_id=record.connection_id,
        connection_name=record.name,
        peer_instance_id=record.peer_instance_id,
        connected=connected,
        agents=agents,
    )
