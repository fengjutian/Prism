"""插件的「每 Agent 配置」接口。

权限与注册对齐：读配置要 ``read:tools``，改配置要 ``write:tools``。
但**改配置不产生执行能力**——插件装没装是平台超管的事（见 `plugin_market.py`），
这里只能改「已经装好的插件在这个 Agent 上用哪些参数」。

路由必须排在 ``/tools/{tool_id}`` 之前，理由同 `plugin_market.py` 的模块说明。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_TOOLS, Principal
from app.models.entities import Agent
from app.schemas.dto import (
    PluginConfigFieldRead,
    PluginConfigRead,
    PluginConfigWrite,
)
from app.services.audit.service import AuditService
from app.services.integrations import plugin_config
from app.services.integrations.plugins import find_plugin

router = APIRouter(
    prefix="/api/v1",
    tags=["tools"],
    dependencies=[Depends(get_principal)],
)


def _agent_or_404(db: Session, agent_id: str) -> Agent:
    """Agent 必须存在且属于当前租户。

    ``db.get`` 走的是租户过滤的会话，跨租户 id 会直接查不到，
    因此这里不额外写租户条件——多写一遍反而会掩盖过滤是否生效。
    """
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(ErrorCode.NOT_FOUND, f"Agent {agent_id} 不存在", status_code=404)
    return agent


def _read_payload(
    db: Session, *, name: str, agent_id: str
) -> PluginConfigRead:
    spec = find_plugin(name)
    if spec is None:
        raise AppError(
            ErrorCode.NOT_FOUND, f"插件 {name} 不在插件目录里", status_code=404
        )
    return PluginConfigRead(
        tool_name=name,
        agent_id=agent_id,
        fields=[PluginConfigFieldRead(**item.to_dict()) for item in spec.config_fields],
        config=plugin_config.resolve_config(db, agent_id=agent_id, tool_name=name),
    )


@router.get("/tools/plugins/{name}/config", response_model=PluginConfigRead)
def get_plugin_config(
    name: str,
    agent_id: str = Query(..., description="Agent id"),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """读一个 Agent 在这个插件上的配置（含清单默认值）。"""
    _agent_or_404(db, agent_id)
    return _read_payload(db, name=name, agent_id=agent_id)


@router.put("/tools/plugins/{name}/config", response_model=PluginConfigRead)
def put_plugin_config(
    name: str,
    body: PluginConfigWrite,
    agent_id: str = Query(..., description="Agent id"),
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """覆盖一个 Agent 在这个插件上的配置。

    整份覆盖而不是逐字段合并：配置项很少，而「合并」会让删掉一个可选值
    变成一件做不到的事。必填项缺失会 422，不会悄悄用默认值填上。
    """
    _agent_or_404(db, agent_id)
    saved = plugin_config.save_config(
        db, agent_id=agent_id, tool_name=name, values=body.config
    )
    AuditService(db).record(
        action="plugin.config.update",
        actor=principal_actor(principal),
        resource=f"plugin:{name}",
        decision="allow",
        reason="更新插件在 Agent 上的配置",
        detail={"plugin": name, "agent_id": agent_id, "keys": sorted(saved)},
    )
    return _read_payload(db, name=name, agent_id=agent_id)


@router.delete("/tools/plugins/{name}/config", status_code=status.HTTP_204_NO_CONTENT)
def delete_plugin_config(
    name: str,
    agent_id: str = Query(..., description="Agent id"),
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """删掉配置，回到插件清单里的默认值。"""
    _agent_or_404(db, agent_id)
    plugin_config.clear_config(db, agent_id=agent_id, tool_name=name)
    AuditService(db).record(
        action="plugin.config.clear",
        actor=principal_actor(principal),
        resource=f"plugin:{name}",
        decision="allow",
        reason="清除插件在 Agent 上的配置",
        detail={"plugin": name, "agent_id": agent_id},
    )
