"""插件的「每 Agent 配置」：校验、读写、随调用下发。

分层：

- **插件清单**（`plugins.py` 的 ``config_fields``）声明有哪些字段、什么类型；
- **这里**负责把值收敛进声明过的形状，并拒绝多余字段；
- **数据库**（``agent_tool_configs``）每个 (租户, Agent, 工具) 一行；
- **执行**（`tool_executor.py`）把值塞进插件 stdin 的信封里，
  模型完全看不到它——它不是工具调用参数，不经过 JSON Schema 校验。

为什么不做自由 JSON：配置会随**每次**调用发给一个子进程，形状不固定就没有
「这个值能不能写进数据库」的判断，最后变成插件自己解析、自己报错。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import AgentToolConfig
from app.services.integrations.plugins import ConfigField, PluginSpec, find_plugin

logger = logging.getLogger(__name__)

MAX_CONFIG_VALUE_CHARS = 2000


def _validate_value(item: ConfigField, value: Any) -> Any:
    """把一个字段值收敛成声明过的类型；不合规抛 422。"""
    if item.type == "text":
        if not isinstance(value, str):
            raise AppError(
                ErrorCode.VALIDATION_ERROR, f"配置项 {item.name} 必须是字符串", status_code=422
            )
        if len(value) > item.max_length:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"配置项 {item.name} 超过 {item.max_length} 个字符",
                status_code=422,
            )
        return value

    if item.type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AppError(
                ErrorCode.VALIDATION_ERROR, f"配置项 {item.name} 必须是数字", status_code=422
            )
        return value

    if item.type == "boolean":
        if not isinstance(value, bool):
            raise AppError(
                ErrorCode.VALIDATION_ERROR, f"配置项 {item.name} 必须是布尔值", status_code=422
            )
        return value

    # select
    if not isinstance(value, str) or value not in item.options:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"配置项 {item.name} 必须是 {'/'.join(item.options)} 之一",
            status_code=422,
        )
    return value


def validate_config(spec: PluginSpec, values: dict[str, Any]) -> dict[str, Any]:
    """按清单声明校验一份配置，返回**补齐默认值**后的结果。

    多余字段直接拒绝而不是丢弃：多半是插件改名后前端缓存了旧表单，
    悄悄丢掉会让人以为值生效了。
    """
    if not isinstance(values, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "配置必须是对象", status_code=422)

    declared = {item.name: item for item in spec.config_fields}
    unknown = sorted(set(values) - set(declared))
    if unknown:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"插件 {spec.name} 没有这些配置项：{', '.join(unknown)}",
            status_code=422,
        )

    resolved: dict[str, Any] = {}
    for name, item in declared.items():
        if name in values:
            resolved[name] = _validate_value(item, values[name])
            continue
        if item.default is not None:
            resolved[name] = item.default
            continue
        if item.required:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, f"配置项 {name} 是必填的", status_code=422
            )
    return resolved


def _row(db: Session, *, agent_id: str, tool_name: str) -> AgentToolConfig | None:
    return db.scalar(
        select(AgentToolConfig).where(
            AgentToolConfig.agent_id == agent_id,
            AgentToolConfig.tool_name == tool_name,
        )
    )


def stored_config(db: Session, *, agent_id: str | None, tool_name: str) -> dict[str, Any]:
    """读一个 Agent 的配置；没有行或没给 agent 就是空字典。"""
    if not agent_id:
        return {}
    row = _row(db, agent_id=agent_id, tool_name=tool_name)
    if row is None or not isinstance(row.config, dict):
        return {}
    return dict(row.config)


def resolve_config(db: Session, *, agent_id: str | None, tool_name: str) -> dict[str, Any]:
    """执行时用的配置：存下来的值 + 清单里的默认值。

    插件被升级后可能多出带默认值的字段——这里补默认值，老配置不会因为
    少一个键就让插件拿到 ``undefined``。
    """
    stored = stored_config(db, agent_id=agent_id, tool_name=tool_name)
    spec = _spec_for_tool(tool_name)
    if spec is None:
        return stored
    merged = spec.default_config()
    merged.update(stored)
    return merged


def save_config(
    db: Session, *, agent_id: str, tool_name: str, values: dict[str, Any]
) -> dict[str, Any]:
    """校验并落库。返回补齐默认值后的配置。"""
    spec = _spec_for_tool(tool_name)
    if spec is None:
        raise AppError(
            ErrorCode.NOT_FOUND, f"插件 {tool_name} 不在插件目录里", status_code=404
        )
    if not spec.config_fields:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, f"插件 {tool_name} 没有声明任何配置项", status_code=422
        )
    resolved = validate_config(spec, values)

    row = _row(db, agent_id=agent_id, tool_name=tool_name)
    if row is None:
        row = AgentToolConfig(agent_id=agent_id, tool_name=tool_name, config=resolved)
        db.add(row)
    else:
        row.config = resolved
    db.commit()
    db.refresh(row)
    return dict(row.config or {})


def clear_config(db: Session, *, agent_id: str, tool_name: str) -> None:
    """删掉一个 Agent 对某工具的配置（回到清单默认值）。"""
    row = _row(db, agent_id=agent_id, tool_name=tool_name)
    if row is None:
        return
    db.delete(row)
    db.commit()


def _spec_for_tool(tool_name: str) -> PluginSpec | None:
    """按工具名找插件。

    工具名与插件名一一对应（注册时 ``config.plugin`` 就是插件名），
    因此这里可以直接按名字查；找不到说明插件已经从目录里删了。
    """
    return find_plugin(tool_name)
