"""策略规则：允许 / 拒绝一条工具调用。

规则默认不存在，也就是**默认拒绝**——放行必须显式写一条 allow 规则，
并且只对声明的 Agent 生效（`agent_id` 为空表示全局规则）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.pagination import PageParams
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import Agent, AgentToolConfig, PolicyRule
from app.schemas.dto import Page, PolicyRuleCreate, PolicyRuleRead, as_read
from app.services.audit.service import AuditService
from app.services.tooling.core.validation import assert_approval_flow
from app.services.tooling.workspace import shell

router = APIRouter()


class ShellSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: shell.Mode
    runtime: shell.Runtime


@router.put("/agents/{agent_id}/shell-settings", responses=CONFLICT_ERRORS)
def save_shell_settings(
    agent_id: str,
    payload: ShellSettings,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
) -> ShellSettings:
    agent = get_or_404(db, Agent, agent_id, "Agent")
    values = payload.model_dump()
    if payload.mode == "workspace":
        values["grant"] = agent.local_directory_grant_key
        if not shell.valid_grant(agent, values):
            raise AppError(ErrorCode.POLICY_DENIED, shell.EDIT_REQUIRED, status_code=403)
    row = shell.shell_row(db, agent_id)
    if row is None:
        row = AgentToolConfig(agent_id=agent_id, tool_name=shell.CONFIG_KEY)
        db.add(row)
    row.config = values
    AuditService(db).record(
        action="policy.shell", actor=principal_actor(principal), resource=f"agent:{agent_id}",
        decision=payload.mode, detail=payload.model_dump(),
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
