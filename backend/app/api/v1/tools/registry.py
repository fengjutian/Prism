"""工具注册表本体：注册、列表、读取、更新。

配置校验（MCP 服务器是否存在、执行器镜像与参数、插件是否在目录里）都下沉到
`app/services/tooling/core/validation.py`——它们与 HTTP 无关，CLI / 导入脚本
注册工具时同样要成立。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.pagination import PageParams
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_TOOLS, Principal
from app.db.session import get_db
from app.models.entities import ToolDefinition
from app.schemas.dto import Page, ToolCreate, ToolRead, ToolUpdate
from app.services.audit.service import AuditService
from app.services.tooling.core.categories import tool_classification
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS
from app.services.tooling.core.registry import ToolRegistry, assert_valid_schema
from app.services.tooling.core.validation import assert_approval_flow, assert_tool_config

router = APIRouter()


@router.post("/tools", response_model=ToolRead, status_code=status.HTTP_201_CREATED, responses=CONFLICT_ERRORS)
def create_tool(
    payload: ToolCreate,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    registry = ToolRegistry(db)
    if registry.get_by_name(payload.name) is not None:
        raise AppError(ErrorCode.CONFLICT, f"工具 {payload.name} 已存在", status_code=409)

    # 注册时就校验 schema 本身合法，避免把坏契约存进库。
    assert_valid_schema(payload.input_schema)
    if payload.output_schema is not None:
        assert_valid_schema(payload.output_schema)
    assert_tool_config(
        db=db,
        execution_type=payload.execution_type,
        config=payload.config,
        input_schema=payload.input_schema,
        approval_flow_id=payload.approval_flow_id,
    )

    tool = ToolDefinition(**payload.model_dump())
    db.add(tool)
    AuditService(db).record(
        action="tool.register",
        actor=principal_actor(principal),
        resource=f"tool:{payload.name}",
        decision="allow",
        reason="注册工具定义",
        detail={
            "execution_type": payload.execution_type,
            "permissions": payload.permissions,
            "timeout_seconds": payload.timeout_seconds,
        },
    )
    db.commit()
    db.refresh(tool)
    return tool


def _tool_read(tool: ToolDefinition) -> ToolRead:
    """补上「默认放行」这个派生字段：它由策略表决定，不落库。"""
    data = ToolRead.model_validate(tool)
    data.default_allowed = tool.execution_type == "builtin" and tool.name in DEFAULT_ALLOWED_TOOLS
    return data


@router.get("/tools", response_model=Page[ToolRead])
def list_tools(
    page: PageParams = Depends(),
    category: str | None = None,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    classification = tool_classification()
    filters = [classification == category] if category else []
    total = count_rows(db, ToolDefinition, *filters)
    rows = db.execute(
        select(ToolDefinition, classification)
        .where(*filters)
        .order_by(ToolDefinition.name)
        .limit(page.limit)
        .offset(page.offset)
    )
    return Page[ToolRead](
        items=[_tool_read(item).model_copy(update={"category": key}) for item, key in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/tools/{tool_id}", response_model=ToolRead, responses=CONFLICT_ERRORS)
def get_tool(
    tool_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _tool_read(get_or_404(db, ToolDefinition, tool_id, "Tool"))


@router.patch("/tools/{tool_id}", response_model=ToolRead, responses=CONFLICT_ERRORS)
def update_tool(
    tool_id: str,
    payload: ToolUpdate,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    tool = get_or_404(db, ToolDefinition, tool_id, "Tool")
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    # exclude_none 会把「显式传 null 清除审批链」也一起吞掉，这里单独处理。
    if "approval_flow_id" in payload.model_fields_set:
        assert_approval_flow(db, payload.approval_flow_id)
        tool.approval_flow_id = payload.approval_flow_id
        changes.pop("approval_flow_id", None)
    if "output_schema" in payload.model_fields_set and payload.output_schema is None:
        tool.output_schema = None
        changes.pop("output_schema", None)
    if "output_schema" in changes and changes["output_schema"] is not None:
        assert_valid_schema(changes["output_schema"])
    for key, value in changes.items():
        setattr(tool, key, value)
    AuditService(db).record(
        action="tool.update",
        actor=principal_actor(principal),
        resource=f"tool:{tool.name}",
        decision="allow",
        reason="更新工具定义",
        detail={"changed_fields": sorted(changes)},
    )
    db.commit()
    db.refresh(tool)
    return tool
