"""内置工具 ``agent_list``：把租户里可派活的 Agent 列给模型。

``spawn_subagent`` 一直存在，但模型**看不见有哪些 Agent**，只能从提示词或上文里
猜一个 id——猜错就是 404，白烧一轮。Octop 的 ``agent_list`` 补的正是这一步。

只暴露「派活需要的最小信息」：id、名字、一句话描述、模型。
不返回提示词、密钥、绑定关系——列清单不该变成配置泄露。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.tool_scope import resolve_access
from app.models.entities import Agent, ToolDefinition
from app.services.governance.policy import PolicyEngine
from app.services.tooling.office.shared.dependencies import _dependencies

logger = logging.getLogger(__name__)

AGENT_LIST_TOOL = "agent_list"
MAX_AGENTS = 50
MAX_DESCRIPTION_CHARS = 160

AGENT_LIST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "maxLength": 120,
            "description": "可选：按名字/描述过滤（大小写不敏感）",
        },
        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_AGENTS, "default": 20},
    },
    "additionalProperties": False,
}

AGENT_LIST_DESCRIPTION = (
    "列出当前租户里的 Agent（id / 名字 / 描述 / 模型），用于决定把任务派给谁。派活时把 id 传给 spawn_subagent。"
)


def run_agent_list(
    db: Session, arguments: dict[str, Any], *, current_agent_id: str | None = None
) -> dict[str, Any]:
    try:
        limit = int(arguments.get("limit") or 20)
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(limit, MAX_AGENTS))
    needle = str(arguments.get("query") or "").strip().lower()

    rows = list(db.scalars(select(Agent).order_by(Agent.name)).all())
    if needle:
        rows = [
            row for row in rows if needle in (row.name or "").lower() or needle in (row.description or "").lower()
        ]
    truncated = len(rows) > limit
    items = [
        {
            "id": row.id,
            "name": row.name,
            "description": (row.description or "")[:MAX_DESCRIPTION_CHARS],
            "model": row.model,
            "is_self": row.id == current_agent_id,
        }
        for row in rows[:limit]
    ]
    return {
        "agents": items,
        "count": len(items),
        "truncated": truncated,
        "hint": (
            "派活时把目标 id 传给 spawn_subagent；is_self=true 的是你自己，不要派给自己。"
            "没有合适的 Agent 就自己做，不要为此反复列清单。"
        ),
    }


def ensure_agent_list_tool(db: Session) -> list[str]:
    """注册 ``agent_list``；已存在就不动。"""
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == AGENT_LIST_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=AGENT_LIST_TOOL,
            description=AGENT_LIST_DESCRIPTION,
            input_schema=AGENT_LIST_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=True,
            timeout_seconds=10.0,
        )
    )
    db.flush()
    logger.info("已注册内置工具", extra={"fields": {"tools": [AGENT_LIST_TOOL]}})
    return [AGENT_LIST_TOOL]


ACCESS_TOOL = "agent.explain_tool_access"


def ensure_access_tool(db: Session) -> None:
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == ACCESS_TOOL)):
        return
    db.add(
        ToolDefinition(
            name=ACCESS_TOOL,
            description="检查指定工具在当前 Agent 的注册、启用、绑定、策略裁决和本轮可见状态。",
            input_schema={
                "type": "object",
                "properties": {"tool_name": {"type": "string", "minLength": 1, "maxLength": 256}},
                "required": ["tool_name"],
                "additionalProperties": False,
            },
            execution_type="builtin",
            enabled=True,
            read_only=True,
            timeout_seconds=10,
        )
    )
    db.flush()


def explain_access(db: Session, name: str, agent_id: str | None, offered: list[str] | None):
    tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == name))
    result = {
        "tool_name": name,
        "registered": tool is not None,
        "offered_this_turn": None if offered is None else name in offered,
    }
    if tool is None:
        return {**result, "available": False, "error_code": "tool_not_found"}
    agent = db.get(Agent, agent_id) if agent_id else None
    engine = PolicyEngine(db)
    rule = engine.evaluate(agent_id=agent_id, tool_name=name)
    missing = _dependencies([tool]).get(name, [])
    access = resolve_access(engine, agent, tool, missing, agent_id=agent_id)
    decision = access.decision
    return {
        **result,
        "enabled": tool.enabled,
        "binding_allows": access.bound,
        "available": access.available,
        "blocking_reasons": list(access.reasons),
        "error_code": access.error_code,
        "missing_dependencies": missing,
        "requires_approval": access.requires_approval,
        "directory_guard_enabled": engine.directory_guard_enabled(agent_id),
        "rule_id": rule.rule_id,
        "rule_effect": rule.effect,
        "policy_allowed": bool(decision and decision.allowed),
        "reason": decision.reason if decision else "工具已停用",
    }
