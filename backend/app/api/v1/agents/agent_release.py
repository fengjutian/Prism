"""Agent 的发布与灰度接口。

与版本接口分开：版本是「存档」，发布是「线上生效」。两者的权限也不同——
存一版只需要改配置的权限，发一版等于改变线上行为，同样用 `write:agents`，
但动作会单独写审计。

设计文档：docs/features/agents/agent-releases.md
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.schemas.dto import (
    AgentReleaseCreate,
    AgentReleaseRead,
    AgentReleaseTrafficUpdate,
    ErrorEnvelope,
)
from app.services.agents.catalog import agent_releases
from app.services.audit.service import AuditService
from app.services.governance import abac

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "发布状态冲突"},
}

router = APIRouter(prefix="/api/v1", tags=["agent-releases"], dependencies=[Depends(get_principal)])


def _get_release_or_404(db: Session, agent_id: str, release_id: str):
    release = agent_releases.get_release(db, agent_id, release_id)
    if release is None:
        raise AppError(ErrorCode.NOT_FOUND, "发布不存在", status_code=404)
    return release


def _agent_or_403(db: Session, principal: Principal, agent_id: str, *, action: str) -> Agent:
    """发布历史包含完整配置快照，必须跟 Agent 本身过同一道资源授权。"""
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action=action, resource_type="agent", resource=agent)
    return agent


@router.get(
    "/agents/{agent_id}/releases",
    response_model=list[AgentReleaseRead],
    responses=_ERRORS,
    summary="Agent 的发布列表",
)
def list_releases(
    agent_id: str,
    include_archived: bool = Query(False),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """默认只列生效中的发布；历史发布加 `include_archived=true`。"""
    _agent_or_403(db, principal, agent_id, action="read")
    return agent_releases.list_releases(db, agent_id, include_archived=include_archived)


@router.post(
    "/agents/{agent_id}/releases",
    response_model=AgentReleaseRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
    summary="把某一版发布到 stable / canary",
)
def publish_release(
    agent_id: str,
    payload: AgentReleaseCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """首次发布必须是 `stable`；`canary` 需要已有稳定版。

    发布快照在**这一刻**固化：之后改 Agent、或者旧版本被自动清理，都不影响线上行为。
    """
    agent = _agent_or_403(db, principal, agent_id, action="write")
    release = agent_releases.publish(
        db,
        agent,
        version_id=payload.version_id,
        channel=payload.channel,
        traffic_percent=payload.traffic_percent,
        label=payload.label,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="agent.release.published",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason=f"发布 v{release.version} 到 {release.channel}",
        detail={
            "release_id": release.id,
            "version": release.version,
            "channel": release.channel,
            "traffic_percent": release.traffic_percent,
        },
    )
    db.commit()
    db.refresh(release)
    return release


@router.patch(
    "/agents/{agent_id}/releases/{release_id}",
    response_model=AgentReleaseRead,
    responses=_ERRORS,
    summary="调整灰度比例",
)
def update_release_traffic(
    agent_id: str,
    release_id: str,
    payload: AgentReleaseTrafficUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """只对生效中的 canary 有效；stable 的比例是「剩下的那些」，不能直接设置。"""
    _agent_or_403(db, principal, agent_id, action="write")
    release = _get_release_or_404(db, agent_id, release_id)
    before = release.traffic_percent
    agent_releases.set_traffic(db, release, payload.traffic_percent)
    AuditService(db).record(
        action="agent.release.traffic_changed",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason=f"灰度 {before}% → {payload.traffic_percent}%",
        detail={"release_id": release_id, "from": before, "to": payload.traffic_percent},
    )
    db.commit()
    db.refresh(release)
    return release


@router.post(
    "/agents/{agent_id}/releases/{release_id}/promote",
    response_model=AgentReleaseRead,
    responses=_ERRORS,
    summary="灰度转正",
)
def promote_release(
    agent_id: str,
    release_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """canary 变成 stable，旧 stable 归档。转正是**幂等目标**：执行后全量走这一版。"""
    _agent_or_403(db, principal, agent_id, action="write")
    release = _get_release_or_404(db, agent_id, release_id)
    agent_releases.promote(db, release)
    AuditService(db).record(
        action="agent.release.promoted",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason=f"v{release.version} 转正",
        detail={"release_id": release_id, "version": release.version},
    )
    db.commit()
    db.refresh(release)
    return release


@router.delete(
    "/agents/{agent_id}/releases/{release_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
    summary="撤回灰度（归档）",
)
def archive_release(
    agent_id: str,
    release_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """归档 canary = 灰度撤回，流量回到 stable。

    稳定版不能直接下线：那会让 Agent 没有生效发布。要换稳定版请发布另一版。
    """
    _agent_or_403(db, principal, agent_id, action="write")
    release = _get_release_or_404(db, agent_id, release_id)
    agent_releases.archive(db, release)
    AuditService(db).record(
        action="agent.release.archived",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason=f"归档发布 v{release.version}",
        detail={"release_id": release_id, "version": release.version},
    )
    db.commit()
    return None
