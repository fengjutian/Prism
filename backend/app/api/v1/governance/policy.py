"""策略规则：允许 / 拒绝一条工具调用。

规则默认不存在，也就是**默认拒绝**——放行必须显式写一条 allow 规则，
并且只对声明的 Agent 生效（`agent_id` 为空表示全局规则）。
"""

from __future__ import annotations

from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.pagination import PageParams
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import Agent, AgentToolConfig, PolicyRule, ToolDefinition
from app.schemas.dto import Page, PolicyRuleCreate, PolicyRuleRead, as_read
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.governance.policy import PolicyEngine
from app.services.tooling.core.validation import assert_approval_flow
from app.services.tooling.workspace import desktop_shell, shell

router = APIRouter()

PANEL_RULE = "prism:tool-access"


class ToolAccessChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tools: list[str] = Field(min_length=1, max_length=500)
    effect: Literal["allow", "deny"]
    bind: bool = True
    bind_only: bool = False


@router.put("/agents/{agent_id}/tool-access", responses=CONFLICT_ERRORS)
def change_tool_access(
    agent_id: str,
    payload: ToolAccessChange,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
) -> list[str]:
    """Only replace rules owned by the authorization panel. Preserve independent policies."""
    agent = get_or_404(db, Agent, agent_id, "Agent")
    names = set(payload.tools) - {"*"}
    tools = db.scalars(
        select(ToolDefinition).where(ToolDefinition.enabled.is_(True), ToolDefinition.name.in_(names))
    ).all()
    rules = db.scalars(
        select(PolicyRule)
        .filter_by(agent_id=agent_id, note=PANEL_RULE, priority=100, enabled=True, approval_flow_id=None)
        .where(PolicyRule.tool_name.in_(names))
    ).all()
    engine = PolicyEngine(db)
    changed = []
    for tool in tools:
        current = engine.evaluate_tool(agent_id=agent_id, tool=tool)
        if payload.bind_only or current.allowed == (payload.effect == "allow"):
            continue
        if current.effect == "deny" and current.rule_id is None:
            continue
        owned = [rule for rule in rules if rule.tool_name == tool.name]
        if any(rule.effect == payload.effect for rule in owned):
            continue
        for rule in owned:
            rule.enabled = False
        candidate = PolicyRule(
            agent_id=agent_id, tool_name=tool.name, priority=100, effect=payload.effect, note=PANEL_RULE
        )
        db.add(candidate)
        db.flush()
        if engine.evaluate_tool(agent_id=agent_id, tool=tool).allowed != (payload.effect == "allow"):
            # A rejected grant must not become active when a separate policy expires.
            db.delete(candidate)
            for rule in owned:
                rule.enabled = True
            db.flush()
            continue
        changed.append(tool.name)
    bound = []
    if (
        payload.bind
        and payload.effect == "allow"
        and agent.tool_scope == "allowlist"
        and principal.can(WRITE_AGENTS)
    ):
        abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
        bound = sorted(
            tool.name
            for tool in tools
            if tool.name not in agent.tool_names and engine.evaluate_tool(agent_id=agent_id, tool=tool).allowed
        )
        if bound:
            if len(agent.tool_names) + len(bound) > 50:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR, "绑定工具不能超过 50 个，本次授权未保存。", status_code=422
                )
            agent.tool_names = [*agent.tool_names, *bound]
    if changed or bound:
        AuditService(db).record(
            action="policy.batch",
            actor=principal_actor(principal),
            resource=f"agent:{agent_id}",
            decision=payload.effect,
            reason="批量更新工具授权",
            detail={"agent_id": agent_id, "tools": changed, "effect": payload.effect, "bound": bound},
        )
        db.commit()
    return list(dict.fromkeys([*changed, *bound]))


class ShellSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: shell.Mode
    runtime: shell.Runtime


@router.put("/agents/{agent_id}/shell-settings", responses=CONFLICT_ERRORS)
async def save_shell_settings(
    agent_id: str,
    payload: ShellSettings,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
) -> ShellSettings:
    agent = get_or_404(db, Agent, agent_id, "Agent")
    values = payload.model_dump()
    if payload.mode in desktop_shell.MODES:
        if not desktop_shell.available(payload.mode):
            raise desktop_shell.unavailable()
        values["revision"] = uuid4().hex
    if payload.mode == "workspace" or payload.mode in desktop_shell.MODES:
        values["grant"] = agent.local_directory_grant_key
        if not shell.valid_grant(agent, values):
            raise shell.edit_required_error()
    if payload.mode in desktop_shell.MODES:
        await desktop_shell.probe(payload.mode, values["grant"])
    row = shell.shell_row(db, agent_id)
    if row is None:
        row = AgentToolConfig(agent_id=agent_id, tool_name=shell.CONFIG_KEY)
        db.add(row)
    row.config = values
    AuditService(db).record(
        action="policy.shell",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision=payload.mode,
        detail=payload.model_dump(),
    )
    db.commit()
    return payload


@router.post(
    "/policy-rules",
    response_model=PolicyRuleRead,
    status_code=status.HTTP_201_CREATED,
    responses=CONFLICT_ERRORS,
)
def create_policy_rule(
    payload: PolicyRuleCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    if payload.agent_id is not None:
        get_or_404(db, Agent, payload.agent_id, "Agent")
    assert_approval_flow(db, payload.approval_flow_id)

    values = payload.model_dump()
    existing = db.scalar(select(PolicyRule).filter_by(enabled=True, **values).order_by(PolicyRule.id))
    if existing is not None:
        return existing

    rule = PolicyRule(**values)
    db.add(rule)
    AuditService(db).record(
        action="policy.create",
        actor=principal_actor(principal),
        resource=f"tool:{payload.tool_name}",
        decision=payload.effect,
        reason=payload.note or "创建策略规则",
        detail={
            "agent_id": payload.agent_id,
            "priority": payload.priority,
            "effect": payload.effect,
        },
    )
    db.commit()
    db.refresh(rule)
    return rule


@router.get("/policy-rules", response_model=Page[PolicyRuleRead])
def list_policy_rules(
    agent_id: str | None = Query(default=None),
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = [PolicyRule.agent_id == agent_id] if agent_id else []
    total = count_rows(db, PolicyRule, *conditions)
    statement = select(PolicyRule)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(PolicyRule.priority.desc(), PolicyRule.id).limit(page.limit).offset(page.offset)
    ).all()
    return Page[PolicyRuleRead](
        items=as_read(PolicyRuleRead, items), total=total, limit=page.limit, offset=page.offset
    )
