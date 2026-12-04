"""本地插件：发现与注册进当前租户的工具表。

`GET /tools/plugins` 与 `POST /tools/plugins/{name}/register` 都是**字面路径**，
它们在 `v1/tools/__init__.py` 里排在 `registry.router` **之前**：
FastAPI 按注册顺序匹配，否则 `/tools/plugins` 会被当成 `tool_id="plugins"`
去查工具（这条约束以前只写在 `tool_routes.py` 的一段注释里）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_TOOLS, Principal
from app.db.session import get_db
from app.models.entities import ToolDefinition
from app.schemas.dto import PluginRead, ToolRead
from app.services.audit.service import AuditService
from app.services.integrations.plugins import discover_plugins, find_plugin
from app.services.tooling.tool_registry import ToolRegistry

router = APIRouter()


@router.get("/tools/plugins", response_model=list[PluginRead])
def list_plugins(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出插件目录里已发现的插件，并标注本租户是否已经装上。

    插件本身由运维放在插件目录里；这里只做"发现 + 展示"，不做安装。
    """
    # 只认**插件类型**的工具行。以前这里取的是全部工具名，
    # 于是同名的内置工具（execution_type="builtin"）会被误判成
    # 「这个插件已经装上了」——插件目录里恰好有个和内置工具同名的
    # 插件时，前端会显示已安装，点注册却拿到 409。
    registered = {
        (row.config or {}).get("plugin")
        for row in db.scalars(
            select(ToolDefinition).where(ToolDefinition.execution_type == "plugin")
        ).all()
    }
    return [
        PluginRead(**spec.to_dict(), installed=spec.name in registered)
        for spec in discover_plugins()
    ]


@router.post(
    "/tools/plugins/{name}/register",
    response_model=ToolRead,
    status_code=status.HTTP_201_CREATED,
    responses=CONFLICT_ERRORS,
)
def register_plugin(
    name: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """把插件注册进**当前租户**的工具表。

    注册只是让它出现在工具表里——和别的工具一样，默认被策略拒绝，
    还要显式加 allow 规则才能调用。
    """
    spec = find_plugin(name)
    if spec is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"插件 {name} 不在插件目录里（插件只能由运维放置）",
            status_code=404,
        )

    registry = ToolRegistry(db)
    if registry.get_by_name(spec.name) is not None:
        raise AppError(ErrorCode.CONFLICT, f"工具 {spec.name} 已存在", status_code=409)

    # 只存插件名：插件的位置与命令行由运维放在插件目录里。
    # renderer 是**展示提示**（前端内置渲染器名），不是路径也不是命令，
    # 存它不削弱上面那条安全边界；存下来是为了运行时能把渲染器
    # 随工具结果一起发给前端，而不用再回查插件目录。
    plugin_config: dict[str, object] = {"plugin": spec.name}
    if spec.renderer:
        plugin_config["renderer"] = spec.renderer

    tool = ToolDefinition(
        name=spec.name,
        description=spec.description,
        input_schema=spec.input_schema,
        permissions=spec.permissions,
        timeout_seconds=spec.timeout_seconds,
        execution_type="plugin",
        config=plugin_config,
        enabled=True,
        read_only=spec.read_only,
        requires_approval=spec.requires_approval,
    )
    db.add(tool)
    AuditService(db).record(
        action="tool.register",
        actor=principal_actor(principal),
        resource=f"tool:{spec.name}",
        decision="allow",
        reason="注册本地插件工具",
        detail={
            "execution_type": "plugin",
            "plugin": spec.name,
            "permissions": spec.permissions,
        },
    )
    db.commit()
    db.refresh(tool)
    return tool
