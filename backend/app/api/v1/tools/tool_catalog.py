"""工具目录接口。

按场景把工具名打包，「一键」绑到 Agent 上。目录本身**不引入执行语义**——
应用之后跑的还是原来那条路：Agent 绑定了哪些工具 → 工具网关校验 → 审计 → 执行。

默认关闭（`TOOL_CATALOG_ENABLED=false`）：没开时端点返回 404。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_POLICY, Principal
from app.schemas.dto import ErrorEnvelope
from app.schemas.tool_catalog_dto import (
    ToolCatalogApply,
    ToolCatalogApplyRead,
    ToolCatalogListRead,
    ToolCatalogRead,
    ToolCatalogWrite,
)
from app.services.tooling.core import catalog as tool_catalog

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "功能未启用或目录/Agent 不存在"},
    422: {"model": ErrorEnvelope, "description": "工具名不存在或目录不可删"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["tool-catalogs"],
    dependencies=[Depends(get_principal)],
)


def require_enabled() -> None:
    """功能没开就当没有这个接口（404），不是 5xx。"""
    if not settings.tool_catalog_enabled:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "工具目录功能未启用",
            status_code=404,
        )


def _read(catalog, tool_names: list[str]) -> ToolCatalogRead:
    return ToolCatalogRead(
        id=catalog.id,
        name=catalog.name,
        description=catalog.description,
        is_builtin=catalog.is_builtin,
        tool_names=tool_names,
        created_at=catalog.created_at.isoformat(),
        updated_at=catalog.updated_at.isoformat(),
    )


@router.get("/tool-catalogs", response_model=ToolCatalogListRead, responses=_ERRORS)
def list_tool_catalogs(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出本租户的工具目录（出厂目录在前）。"""
    require_enabled()
    items = [
        _read(catalog, tool_catalog.catalog_tool_names(db, catalog.id))
        for catalog in tool_catalog.list_catalogs(db)
    ]
    return ToolCatalogListRead(items=items)


@router.post(
    "/tool-catalogs",
    response_model=ToolCatalogRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_tool_catalog(
    payload: ToolCatalogWrite,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """建一个自定义工具目录。

    引用了注册表里没有的工具名 → **422**（不静默忽略：
    静默忽略会让「目录里少了一个工具」永远没人知道）。
    """
    require_enabled()
    catalog = tool_catalog.create_catalog(
        db,
        name=payload.name,
        description=payload.description,
        tool_names=payload.tool_names,
        actor=principal_actor(principal),
    )
    db.commit()
    db.refresh(catalog)
    return _read(catalog, tool_catalog.catalog_tool_names(db, catalog.id))


@router.post(
    "/tool-catalogs/{catalog_id}/apply",
    response_model=ToolCatalogApplyRead,
    responses=_ERRORS,
)
def apply_tool_catalog(
    catalog_id: str,
    payload: ToolCatalogApply,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """把目录里的工具绑定到某个 Agent（**覆盖**语义）。

    绑定后该 Agent 的工具集就是目录里的这批工具。
    注意这是**收窄**：策略（`PolicyEngine`）仍然管着能不能调，
    目录只是再叠一层「这个 Agent 用哪些工具」。
    """
    require_enabled()
    agent, names = tool_catalog.apply_catalog(
        db,
        catalog_id=catalog_id,
        agent_id=payload.agent_id,
        actor=principal_actor(principal),
    )
    db.commit()
    return ToolCatalogApplyRead(
        agent_id=agent.id,
        catalog_id=catalog_id,
        tool_names=names,
    )


@router.delete(
    "/tool-catalogs/{catalog_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_tool_catalog(
    catalog_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    """删一个自定义目录（出厂目录不可删 → 422）。"""
    require_enabled()
    tool_catalog.delete_catalog(db, catalog_id=catalog_id, actor=principal_actor(principal))
    db.commit()
    return None
