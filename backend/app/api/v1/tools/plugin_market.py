"""插件市场接口。

**权限分成两半**（理由见 `app/services/integrations/plugin_market.py` 的模块说明）：

- 浏览（列表、详情）只要 ``read:tools``——市场里放什么不影响看的人
  能不能执行它；
- 安装、卸载只给**平台超管**。租户管理员有 ``write:tools``，但那是
  「注册工具」的权限，不该顺带变成宿主级代码执行。

路由必须排在 ``/tools/{tool_id}`` 之前：FastAPI 按注册顺序匹配，
否则 ``GET /tools/plugins/market`` 会被当成 ``tool_id="plugins"``。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.schemas.dto import MarketPluginRead
from app.services.audit.service import AuditService
from app.services.integrations import plugin_market

router = APIRouter(
    prefix="/api/v1",
    tags=["tools"],
    dependencies=[Depends(get_principal)],
)


def _require_platform_admin(principal: Principal) -> None:
    """平台超管才能装/卸插件。

    判定照抄跨租户用量的那道门：先要 admin 角色，再要 platform_admin 标记。
    少任何一道都不放行——租户管理员即使拿到了全部权限也不行。
    """
    if not principal.platform_admin or principal.role != "admin":
        raise AppError(
            ErrorCode.FORBIDDEN,
            "安装/卸载插件需要平台超管权限（is_platform_admin）",
            status_code=403,
        )


@router.get("/tools/plugins/market", response_model=list[MarketPluginRead])
def list_market_plugins(
    q: str = Query("", description="关键词，匹配名称/标题/描述/标签"),
    category: str = Query("", description="分类，空表示不限"),
    principal: Principal = Depends(require_permission(READ)),
):
    """列出市场条目。只读——看市场不需要任何写权限。"""
    entries = plugin_market.discover_market(query=q, category=category)
    return [MarketPluginRead(**entry.to_dict()) for entry in entries]


@router.get("/tools/plugins/market/{plugin_id}", response_model=MarketPluginRead)
def get_market_plugin(
    plugin_id: str,
    principal: Principal = Depends(require_permission(READ)),
):
    """市场条目详情。"""
    entry = plugin_market.find_market_plugin(plugin_id)
    if entry is None:
        raise AppError(
            ErrorCode.NOT_FOUND, f"市场里没有插件 {plugin_id}", status_code=404
        )
    return MarketPluginRead(**entry.to_dict())


@router.post("/tools/plugins/market/{plugin_id}/install", response_model=MarketPluginRead)
def install_market_plugin(
    plugin_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """把市场条目装进插件目录。**平台超管专用。**"""
    _require_platform_admin(principal)
    entry = plugin_market.install_market_plugin(plugin_id)
    AuditService(db).record(
        action="plugin.market.install",
        actor=principal_actor(principal),
        resource=f"plugin:{plugin_id}",
        decision="allow",
        reason="从插件市场安装插件",
        detail={"plugin": plugin_id, "version": entry.version},
    )
    return MarketPluginRead(**entry.to_dict())


@router.post("/tools/plugins/market/{plugin_id}/upgrade", response_model=MarketPluginRead)
def upgrade_market_plugin(
    plugin_id: str,
    allow_downgrade: bool = Query(False, description="市场版本更旧时是否允许回滚"),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """把已安装插件换成市场里的版本。**平台超管专用。**

    默认拒绝降级：运维把市场回滚一版，不该让所有实例跟着静默变旧。
    """
    _require_platform_admin(principal)
    entry = plugin_market.upgrade_market_plugin(
        plugin_id, allow_downgrade=allow_downgrade
    )
    AuditService(db).record(
        action="plugin.market.upgrade",
        actor=principal_actor(principal),
        resource=f"plugin:{plugin_id}",
        decision="allow",
        reason="升级插件到市场版本",
        detail={
            "plugin": plugin_id,
            "version": entry.version,
            "installed_version": entry.installed_version,
            "allow_downgrade": allow_downgrade,
        },
    )
    return MarketPluginRead(**entry.to_dict())


@router.delete("/tools/plugins/market/{plugin_id}", status_code=204)
def uninstall_market_plugin(
    plugin_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """从插件目录移除已安装的插件。**平台超管专用。**"""
    _require_platform_admin(principal)
    plugin_market.uninstall_market_plugin(plugin_id)
    AuditService(db).record(
        action="plugin.market.uninstall",
        actor=principal_actor(principal),
        resource=f"plugin:{plugin_id}",
        decision="allow",
        reason="从插件目录卸载插件",
        detail={"plugin": plugin_id},
    )
