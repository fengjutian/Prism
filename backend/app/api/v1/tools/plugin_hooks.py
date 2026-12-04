"""钩子插件：租户内启用 / 停用 / 查看。

启用钩子要 ``write:tools``——它是租户级配置（「我的租户要不要让这个钩子
插手工具调用」），不是宿主级安装。装插件本体仍然是平台超管的事。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.security import READ, WRITE_TOOLS, Principal
from app.schemas.dto import (
    PluginHookBind,
    PluginHookBindingRead,
    PluginHookListRead,
)
from app.services.audit.service import AuditService
from app.services.integrations import plugin_hooks
from app.services.integrations.plugins import discover_plugins

router = APIRouter(
    prefix="/api/v1",
    tags=["tools"],
    dependencies=[Depends(get_principal)],
)


def _available_hooks() -> list[str]:
    return [spec.name for spec in discover_plugins() if spec.kind == "hook"]


@router.get("/tools/plugins/hooks", response_model=PluginHookListRead)
def list_plugin_hooks(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """当前租户启用了哪些钩子，以及宿主上有哪些钩子插件可用。"""
    bindings = [
        PluginHookBindingRead(
            plugin_name=row.plugin_name,
            events=list(row.events or []),
            enabled=bool(row.enabled),
        )
        for row in plugin_hooks.list_bindings(db)
    ]
    return PluginHookListRead(bindings=bindings, available=_available_hooks())


@router.put(
    "/tools/plugins/{name}/hook",
    response_model=PluginHookBindingRead,
    status_code=status.HTTP_200_OK,
)
def bind_plugin_hook(
    name: str,
    body: PluginHookBind,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """在本租户启用一个钩子插件（可只订阅部分事件）。"""
    row = plugin_hooks.bind_hook(db, name, body.events)
    AuditService(db).record(
        action="plugin.hook.bind",
        actor=principal_actor(principal),
        resource=f"plugin:{name}",
        decision="allow",
        reason="启用钩子插件",
        detail={"plugin": name, "events": list(row.events or [])},
    )
    # bind_hook 已经提交过绑定行，审计行必须再提交一次——
    # 否则它跟着请求结束一起回滚，留下「操作成功但没有审计」的记录。
    db.commit()
    return PluginHookBindingRead(
        plugin_name=row.plugin_name,
        events=list(row.events or []),
        enabled=bool(row.enabled),
    )


@router.delete("/tools/plugins/{name}/hook", status_code=status.HTTP_204_NO_CONTENT)
def unbind_plugin_hook(
    name: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """停用本租户里的一个钩子插件。"""
    plugin_hooks.unbind_hook(db, name)
    AuditService(db).record(
        action="plugin.hook.unbind",
        actor=principal_actor(principal),
        resource=f"plugin:{name}",
        decision="allow",
        reason="停用钩子插件",
        detail={"plugin": name},
    )
    db.commit()
