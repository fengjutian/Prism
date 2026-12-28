"""Agent 的配置版本：看历史、手动存档、回滚。

与 Agent 自身的增删改放在不同模块：主路由已经很大，而版本历史是一条
独立的轴（一条 Agent 的 N 个版本），混在一起会让两边都难读。

设计文档：docs/features/agents/agent-versions.md
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.schemas.dto import (
    AgentRestoreResult,
    AgentVersionCreate,
    AgentVersionRead,
    AgentVersionSummary,
    ErrorEnvelope,
)
from app.services.agents.catalog import agent_versions
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.skills_catalog.skills import assert_skills_exist, inactive_skills

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
}

router = APIRouter(prefix="/api/v1", tags=["agent-versions"], dependencies=[Depends(get_principal)])


def _get_version_or_404(db: Session, agent_id: str, version_id: str):
    version = agent_versions.get_version(db, agent_id, version_id)
    if version is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "版本不存在",
            status_code=404,
        )
    return version


@router.get(
    "/agents/{agent_id}/versions",
    response_model=list[AgentVersionSummary],
    responses=_ERRORS,
    summary="Agent 的版本历史",
)
def list_agent_versions(
    agent_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """按版本号降序返回。列表**不含快照全文**——要看正文去取详情。

    `is_current` 标出「Agent 现在就是这一版」。回滚不新增版本，所以回滚之后
    最后一版不再是当前状态；没有这个标记，用户只能靠猜哪个版本在生效。
    """
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    current = agent_versions.snapshot_of(agent)
    items = agent_versions.list_versions(db, agent_id)
    return [
        {
            "id": item.id,
            "agent_id": item.agent_id,
            "version": item.version,
            "label": item.label,
            "source": item.source,
            "changed": item.changed,
            "created_by": item.created_by,
            "created_at": item.created_at,
            "is_current": (item.snapshot or {}) == current,
        }
        for item in items
    ]


@router.get(
    "/agents/{agent_id}/versions/{version_id}",
    response_model=AgentVersionRead,
    responses=_ERRORS,
    summary="某个版本的详情",
)
def get_agent_version(
    agent_id: str,
    version_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """含快照全文。"""
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    return _get_version_or_404(db, agent_id, version_id)


@router.post(
    "/agents/{agent_id}/versions",
    response_model=AgentVersionRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
    summary="手动存一版",
)
def create_agent_version(
    agent_id: str,
    payload: AgentVersionCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """存下当前配置作为一个里程碑。

    自动版本已经覆盖了「每次保存后」；这里存的是**有意识留的**版本
    （"上线前""实验版"），它们比自动版本保留得更久。
    """
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    version = agent_versions.create_version(
        db,
        agent,
        source=agent_versions.SOURCE_MANUAL,
        label=payload.label,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="agent.version.created",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason=payload.label or "手动存档",
        detail={"version": version.version},
    )
    db.commit()
    db.refresh(version)
    return version


@router.post(
    "/agents/{agent_id}/versions/{version_id}/restore",
    response_model=AgentRestoreResult,
    responses=_ERRORS,
    summary="回滚到某一版",
)
def restore_agent_version(
    agent_id: str,
    version_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """把 Agent 恢复到某一版。

    **只改快照里有的字段**（name / description / system_prompt / model /
    skill_names），工具授权一概不动。

    回滚**不产生新版本**：回滚是回到一个已有的点，不是产生一个新的点。
    但会写审计——审计记「发生了什么」，版本记「有哪些状态」。

    技能在快照之后被改名或删掉时，回滚会 422 而不是回滚成一个残缺状态：
    运行时对缺失的技能是「跳过而不报错」，那意味着回滚看起来成功了、
    实际少了一组指令。
    """
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    version = _get_version_or_404(db, agent_id, version_id)

    snapshot = version.snapshot or {}
    skill_names = list(snapshot.get("skill_names") or [])
    assert_skills_exist(db, skill_names)
    # 停用的技能不阻断回滚，但要如实报出来：运行时对停用技能是静默跳过，
    # 不说的话「回滚成功」和「配置回来了但一组指令没生效」长得一模一样。
    inactive = inactive_skills(db, skill_names)

    changed = agent_versions.restore_version(agent, version)
    AuditService(db).record(
        action="agent.version.restored",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason=f"回滚到 v{version.version}",
        detail={
            "version": version.version,
            "changed_fields": changed,
            "inactive_skills": inactive,
        },
    )
    db.commit()
    db.refresh(agent)
    return AgentRestoreResult(
        agent=agent,
        restored_version=version.version,
        changed_fields=changed,
        inactive_skills=inactive,
    )
