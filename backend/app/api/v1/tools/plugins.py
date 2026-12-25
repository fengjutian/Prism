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
from app.schemas.dto import (
    PluginAppRead,
    PluginConfigFieldRead,
    PluginRead,
    PluginSkillImportRead,
    PluginUi,
    ToolRead,
)
from app.services.audit.service import AuditService
from app.services.integrations.plugin_skills import import_plugin_skills
from app.services.integrations.plugins import discover_plugins, find_plugin
from app.services.plugins.discovery import discover_packages, find_package
from app.services.plugins.models import PluginPackage
from app.services.tooling.core.registry import ToolRegistry

router = APIRouter()


def _v3_permissions(package: PluginPackage) -> list[str]:
    return [
        *[f"network:{item}" for item in package.permissions.network],
        *[f"filesystem:{item}" for item in package.permissions.filesystem],
        *[f"secret:{item}" for item in package.permissions.secrets],
    ]


def _v3_package_entries(
    package: PluginPackage,
    registered: set[tuple[str, str]],
) -> list[PluginRead]:
    """把 v3 包展开成管理界面能识别的条目。"""
    permissions = _v3_permissions(package)
    entries: list[PluginRead] = []
    for tool in package.tools:
        entries.append(
            PluginRead(
                name=package.tool_full_name(tool),
                description=tool.description,
                version=package.version,
                kind="tool",
                icon=package.icon,
                group=package.group,
                input_schema=tool.input_schema,
                permissions=permissions,
                timeout_seconds=tool.timeout_seconds or package.runtime.timeout_seconds,
                read_only=tool.read_only,
                requires_approval=tool.requires_approval,
                config_fields=[
                    PluginConfigFieldRead.model_validate(item.to_dict()) for item in tool.config_fields
                ],
                installed=(package.id, tool.id) in registered,
                ui=PluginUi(renderer=tool.renderer, entry=tool.ui_entry),
                package=package.id,
                component=tool.id,
            )
        )
    if package.hooks:
        entries.append(
            PluginRead(
                name=package.id,
                description=package.description,
                version=package.version,
                kind="hook",
                icon=package.icon,
                group=package.group,
                input_schema={},
                permissions=permissions,
                timeout_seconds=package.runtime.timeout_seconds,
                read_only=True,
                requires_approval=False,
                package=package.id,
            )
        )
    if package.skill_names:
        entries.append(
            PluginRead(
                name=package.id,
                description=package.description,
                version=package.version,
                kind="skill",
                icon=package.icon,
                group=package.group,
                input_schema={},
                permissions=permissions,
                timeout_seconds=package.runtime.timeout_seconds,
                read_only=True,
                requires_approval=False,
                skills=list(package.skill_names),
                package=package.id,
            )
        )
    return entries


@router.get("/tools/plugins", response_model=list[PluginRead])
def list_plugins(
    principal: Principal = Depends(require_permission(READ)),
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
        (
            str((row.config or {}).get("plugin") or ""),
            str((row.config or {}).get("component") or ""),
        )
        for row in db.scalars(select(ToolDefinition).where(ToolDefinition.execution_type == "plugin")).all()
    }
    result = []
    for spec in discover_plugins():
        data = spec.to_dict()
        # 侧栏应用按权限过滤：没权限的 app 不返回元数据。
        data["apps"] = [app for app in data["apps"] if principal.can(app["permission"])]
        result.append(PluginRead(**data, installed=(spec.name, "") in registered))
    for package in discover_packages():
        if package.legacy:
            continue
        result.extend(_v3_package_entries(package, registered))
    return result


@router.get("/tools/plugins/apps", response_model=list[PluginAppRead])
def list_plugin_apps(
    principal: Principal = Depends(require_permission(READ)),
):
    """列出当前用户可打开的插件侧栏应用。"""
    visible: list[tuple[int, str, str, dict[str, object]]] = []
    for package in discover_packages():
        for app in package.apps:
            if principal.can(app.permission):
                visible.append((app.order, package.id, app.app_id, app.to_dict(package.id, package.version)))
    visible.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in visible]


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
    if spec.kind != "tool":
        # 技能/钩子插件不产生工具行。把它们当成工具注册，会让工具表里出现
        # 一个「名字有、永远调不通」的条目——不如指回它真正的入口。
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件 {name} 的 kind 是 {spec.kind}，不能注册成工具",
            status_code=422,
        )

    registry = ToolRegistry(db)
    if registry.get_by_name(spec.name) is not None:
        raise AppError(ErrorCode.CONFLICT, f"工具 {spec.name} 已存在", status_code=409)

    # 只存插件名：插件的位置与命令行由运维放在插件目录里。
    # renderer 是**展示提示**（前端内置渲染器名），不是路径也不是命令，
    # 存它不削弱上面那条安全边界；存下来是为了运行时能把渲染器
    # 随工具结果一起发给前端，而不用再回查插件目录。
    plugin_config: dict[str, object] = {"plugin": spec.name, "version": spec.version}
    if spec.renderer:
        plugin_config["renderer"] = spec.renderer
    if spec.ui_entry:
        plugin_config["ui_entry"] = spec.ui_entry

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


@router.post(
    "/tools/plugins/{name}/components/{component}/register",
    response_model=ToolRead,
    status_code=status.HTTP_201_CREATED,
    responses=CONFLICT_ERRORS,
)
def register_plugin_component(
    name: str,
    component: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """把 v3 插件包里的一个工具组件注册进当前租户。

    工具名是 ``<包 id>.<组件 id>``，避免多个包出现同名组件时在租户工具表里冲突。
    v2 插件继续使用 ``/tools/plugins/{name}/register``。
    """
    package = find_package(name)
    if package is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"插件 {name} 不在插件目录里（插件只能由运维放置）",
            status_code=404,
        )
    if package.legacy:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件 {name} 是 v2 插件，请使用 /tools/plugins/{name}/register",
            status_code=422,
        )
    tool = next((item for item in package.tools if item.id == component), None)
    if tool is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"插件 {name} 没有工具组件 {component}",
            status_code=404,
        )

    full_name = package.tool_full_name(tool)
    registry = ToolRegistry(db)
    if registry.get_by_name(full_name) is not None:
        raise AppError(ErrorCode.CONFLICT, f"工具 {full_name} 已存在", status_code=409)

    plugin_config: dict[str, object] = {
        "plugin": package.id,
        "component": tool.id,
        "version": package.version,
    }
    if tool.renderer:
        plugin_config["renderer"] = tool.renderer
    if tool.ui_entry:
        plugin_config["ui_entry"] = tool.ui_entry

    permissions = [
        *[f"network:{item}" for item in package.permissions.network],
        *[f"filesystem:{item}" for item in package.permissions.filesystem],
        *[f"secret:{item}" for item in package.permissions.secrets],
    ]
    tool_definition = ToolDefinition(
        name=full_name,
        description=tool.description,
        input_schema=tool.input_schema,
        permissions=permissions,
        timeout_seconds=tool.timeout_seconds or package.runtime.timeout_seconds,
        execution_type="plugin",
        config=plugin_config,
        enabled=True,
        read_only=tool.read_only,
        requires_approval=tool.requires_approval,
    )
    db.add(tool_definition)
    AuditService(db).record(
        action="tool.register",
        actor=principal_actor(principal),
        resource=f"tool:{full_name}",
        decision="allow",
        reason="注册 v3 插件工具组件",
        detail={
            "execution_type": "plugin",
            "plugin": package.id,
            "component": tool.id,
            "version": package.version,
            "permissions": permissions,
        },
    )
    db.commit()
    db.refresh(tool_definition)
    return tool_definition


@router.post(
    "/tools/plugins/{name}/skills/import",
    response_model=PluginSkillImportRead,
    status_code=status.HTTP_201_CREATED,
)
def import_plugin_skills_endpoint(
    name: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """把 kind=skill 插件里的技能导进当前租户的技能库。

    导入是一个**租户动作**，不是安装动作：安装插件是平台超管的事，
    而技能属于租户内容，应该由租户管理员决定要不要。
    """
    imported = import_plugin_skills(db, name)
    AuditService(db).record(
        action="plugin.skills.import",
        actor=principal_actor(principal),
        resource=f"plugin:{name}",
        decision="allow",
        reason="从插件导入技能",
        detail={"plugin": name, "skills": imported},
    )
    # 导入函数自己提交过技能行；审计行要跟着再提交一次，否则会被回滚掉。
    db.commit()
    return PluginSkillImportRead(plugin=name, imported=imported)
