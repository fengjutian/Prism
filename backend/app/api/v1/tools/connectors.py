"""连接器接口：目录、实例、探活、工具同步。

三件事定死在这里：

1. **默认关闭**。``CONNECTORS_ENABLED=false`` 时整个前缀 404——这是把
   「MCP 只能由运维声明」的信任边界扩到用户授权的唯一闸门，见
   docs/features/integrations/connectors.md。
2. **接口里没有任何一处回传凭证**。实例的读模型只有状态与时间戳。
3. **测试与同步都走 ``build_client``**：与执行期完全是同一条传输，
   测试通过不代表执行会挂，反过来也一样。
"""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_TOOLS, Principal
from app.schemas.dto import (
    ConnectorInstanceCreate,
    ConnectorInstanceListRead,
    ConnectorInstanceRead,
    ConnectorInstanceUpdate,
    ConnectorListRead,
    ConnectorRead,
    ConnectorSyncRead,
    ConnectorTestRead,
)
from app.services.audit.service import AuditService
from app.services.connectors.catalog import load_catalog
from app.services.connectors.instances import (
    STATUS_CONNECTED,
    STATUS_ERROR,
    ConnectorService,
    server_name,
)
from app.services.integrations.mcp_client import McpError, build_client
from app.services.integrations.mcp_sync import sync_server_tools

router = APIRouter(tags=["connectors"])


def require_connectors_enabled() -> None:
    if not settings.connectors_enabled:
        raise AppError(ErrorCode.NOT_FOUND, "连接器未启用", status_code=404)


def _locale(request: Request) -> str:
    raw = (request.headers.get("accept-language") or "zh").strip().lower()
    return "en" if raw.startswith("en") else "zh"


def _read(instance) -> ConnectorInstanceRead:
    return ConnectorInstanceRead(
        id=instance.id,
        kind=instance.kind,
        name=instance.name,
        scope=instance.scope,
        auth_kind=instance.auth_kind,
        status=instance.status,
        owner_user_id=instance.owner_user_id,
        created_by=instance.created_by,
        server_name=server_name(instance.id, instance.kind),
        allowed_tools=list(instance.allowed_tools or []),
        allowed_agent_ids=list(instance.allowed_agent_ids or []),
        expires_at=instance.expires_at,
        last_checked_at=instance.last_checked_at,
        created_at=instance.created_at,
    )


async def _probe(spec, timeout: float) -> tuple[bool, int, str]:
    """连一次 MCP 服务器拿工具清单；失败返回可读原因，不抛给调用方。"""
    client = build_client(spec, timeout=timeout)
    try:
        await asyncio.wait_for(client.start(), timeout=timeout)
        tools = await asyncio.wait_for(client.list_tools(), timeout=timeout)
        return True, len(tools), ""
    except TimeoutError:
        return False, 0, "连接超时"
    except McpError as exc:
        return False, 0, f"连接失败：{exc.message}"
    except Exception as exc:
        return False, 0, f"连接失败：{exc}"
    finally:
        with contextlib.suppress(Exception):
            await asyncio.shield(client.close())


@router.get(
    "/connectors/catalog",
    response_model=ConnectorListRead,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
def list_catalog(
    request: Request,
    principal: Principal = Depends(require_permission(READ)),
):
    """连接器目录（随代码发布）。未登录也能读到名字，但这里按既有约定要求凭据。"""
    del principal
    locale = _locale(request)
    return ConnectorListRead(connectors=[ConnectorRead(**entry.to_read(locale)) for entry in load_catalog()])


@router.get(
    "/connector-instances",
    response_model=ConnectorInstanceListRead,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
def list_instances(
    scope: str | None = None,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    rows = ConnectorService(db).list_instances(principal, scope=scope)
    return ConnectorInstanceListRead(instances=[_read(row) for row in rows])


@router.post(
    "/connector-instances",
    response_model=ConnectorInstanceRead,
    status_code=201,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
def create_instance(
    payload: ConnectorInstanceCreate,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    instance = ConnectorService(db).create(
        principal,
        kind=payload.kind,
        name=payload.name,
        scope=payload.scope,
        credentials=payload.credentials,
        allowed_tools=payload.allowed_tools,
        allowed_agent_ids=payload.allowed_agent_ids,
    )
    AuditService(db).record(
        action="connector.created",
        actor=principal_actor(principal),
        resource=f"connector:{instance.id}",
        decision="allow",
        reason=f"连接 {instance.kind}",
        detail={"kind": instance.kind, "scope": instance.scope},
    )
    db.commit()
    return _read(instance)


@router.patch(
    "/connector-instances/{instance_id}",
    response_model=ConnectorInstanceRead,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
def update_instance(
    instance_id: str,
    payload: ConnectorInstanceUpdate,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    service = ConnectorService(db)
    instance = service.get_visible(instance_id, principal)
    service.update(
        instance,
        principal,
        name=payload.name,
        credentials=payload.credentials,
        allowed_tools=payload.allowed_tools,
        allowed_agent_ids=payload.allowed_agent_ids,
    )
    AuditService(db).record(
        action="connector.updated",
        actor=principal_actor(principal),
        resource=f"connector:{instance.id}",
        decision="allow",
        reason="更新连接器",
        detail={"credentials_rotated": payload.credentials is not None},
    )
    db.commit()
    return _read(instance)


@router.delete(
    "/connector-instances/{instance_id}",
    status_code=204,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
def delete_instance(
    instance_id: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    service = ConnectorService(db)
    instance = service.get_visible(instance_id, principal)
    AuditService(db).record(
        action="connector.deleted",
        actor=principal_actor(principal),
        resource=f"connector:{instance.id}",
        decision="allow",
        reason="断开连接器",
        detail={"kind": instance.kind, "scope": instance.scope},
    )
    service.delete(instance, principal)


@router.post(
    "/connector-instances/{instance_id}/test",
    response_model=ConnectorTestRead,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
async def test_instance(
    instance_id: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    service = ConnectorService(db)
    instance = service.get_visible(instance_id, principal)
    spec = await service.spec_ready(instance)
    ok, tool_count, error = await _probe(spec, settings.mcp_http_timeout_seconds)
    service.mark(instance, status=STATUS_CONNECTED if ok else STATUS_ERROR)
    AuditService(db).record(
        action="connector.tested",
        actor=principal_actor(principal),
        resource=f"connector:{instance.id}",
        decision="allow" if ok else "deny",
        reason=error or "探活成功",
        detail={"tool_count": tool_count},
    )
    db.commit()
    return ConnectorTestRead(
        ok=ok,
        status=instance.status,
        tool_count=tool_count,
        error=error,
    )


@router.post(
    "/connector-instances/{instance_id}/sync-tools",
    response_model=ConnectorSyncRead,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
async def sync_instance_tools(
    instance_id: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """把该连接器的工具同步进注册表。

    工具的 ``config`` 里带 ``connector_instance_id``：执行期据此判定
    「这一个工具属于哪条连接」，而不是靠工具名前缀猜。
    """
    service = ConnectorService(db)
    instance = service.get_visible(instance_id, principal)
    spec = await service.spec_ready(instance)
    timeout = settings.mcp_http_timeout_seconds
    client = build_client(spec, timeout=timeout)
    try:
        await asyncio.wait_for(client.start(), timeout=timeout)
        remote_tools = await asyncio.wait_for(client.list_tools(), timeout=timeout)
    except TimeoutError as exc:
        service.mark(instance, status=STATUS_ERROR)
        raise AppError(ErrorCode.TOOL_TIMEOUT, "列举连接器工具超时", status_code=504) from exc
    except McpError as exc:
        service.mark(instance, status=STATUS_ERROR)
        raise AppError(ErrorCode.MCP_ERROR, f"连接连接器失败：{exc.message}", status_code=502) from exc
    finally:
        with contextlib.suppress(Exception):
            await asyncio.shield(client.close())

    from app.services.connectors.instances import filter_tools

    listed = filter_tools(instance, remote_tools)
    result = sync_server_tools(
        db,
        server_name=server_name(instance.id, instance.kind),
        remote_tools=listed,
        actor=principal_actor(principal),
        extra_config={"connector_instance_id": instance.id},
    )
    service.mark(instance, status=STATUS_CONNECTED)
    AuditService(db).record(
        action="connector.tools_synced",
        actor=principal_actor(principal),
        resource=f"connector:{instance.id}",
        decision="allow",
        reason="同步连接器工具",
        detail={"registered": len(result.registered), "skipped": len(result.skipped)},
    )
    db.commit()
    return ConnectorSyncRead(
        instance_id=instance.id,
        server=result.server,
        registered=result.registered,
        skipped=result.skipped,
    )
