"""团队（多 Agent 协作）接口。

设计与边界见 docs/features/agents/team-collaboration.md。
团队会话、偏好与协作看板见 `team_sessions.py`。
"""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404

# `_board_run` 与团队会话模块同源（`team_jobs` 也通过模块属性取它），这里直接复用。
from app.api.v1.identity.team_sessions import _board_run
from app.core.errors import AppError, ErrorCode
from app.core.request_context import run_id_var
from app.core.security import READ, WRITE_AGENTS, Principal
from app.core.tool_scope import permits
from app.db.session import get_db
from app.models.entities import (
    Agent,
    Conversation,
    Team,
    ToolApproval,
)
from app.schemas.dto import (
    ApprovalPending,
    ErrorEnvelope,
    MessageCreate,
    SendMessageResponse,
    TeamCreate,
    TeamMemberRead,
    TeamRead,
    TeamRun,
    TeamUpdate,
)
from app.services.agents.collaboration.team_jobs import job_run
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.audit.service import AuditService
from app.services.conversations.chat_attachments import prepare_message_content
from app.services.governance import abac
from app.services.governance.approvals import ApprovalRequired, pending_info
from app.services.governance.policy import PolicyEngine
from app.services.governance.rate_limit import enforce_run_quota
from app.services.identity import teams
from app.services.model_providers.model_connection import require_vision_route
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.workspace.managed import NAMES

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "名称冲突"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["teams"], dependencies=[Depends(get_principal)])


def _team_read(db: Session, team: Team) -> TeamRead:
    supervisor = db.get(Agent, team.supervisor_agent_id)
    members: list[TeamMemberRead] = []
    for member, agent in teams.member_agents(db, team.id):
        members.append(
            TeamMemberRead(
                agent_id=member.agent_id,
                name=agent.name,
                role=member.role or "",
                description=member.description or "",
            )
        )
    return TeamRead(
        id=team.id,
        name=team.name,
        description=team.description or "",
        supervisor_agent_id=team.supervisor_agent_id,
        supervisor_name=supervisor.name if supervisor else "（已删除）",
        members=members,
        max_concurrency=team.max_concurrency,
        max_runs_per_batch=team.max_runs_per_batch,
        token_budget_per_batch=team.token_budget_per_batch,
        cost_budget_micros_per_batch=team.cost_budget_micros_per_batch,
        aggregation_strategy=team.aggregation_strategy,
        created_at=team.created_at,
        updated_at=team.updated_at,
    )


@router.get("/teams", response_model=list[TeamRead], responses=_ERRORS, summary="团队列表")
def list_teams(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return [_team_read(db, team) for team in teams.list_teams(db)]


@router.post(
    "/teams",
    response_model=TeamRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
    summary="创建团队",
)
def create_team(
    payload: TeamCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    team = teams.create_team(
        db,
        name=payload.name,
        description=payload.description,
        supervisor_agent_id=payload.supervisor_agent_id,
        members=[item.model_dump() for item in payload.members],
        max_concurrency=payload.max_concurrency,
        max_runs_per_batch=payload.max_runs_per_batch,
        token_budget_per_batch=payload.token_budget_per_batch,
        cost_budget_micros_per_batch=payload.cost_budget_micros_per_batch,
        aggregation_strategy=payload.aggregation_strategy,
        actor=principal_actor(principal),
    )
    AuditService(db).record(
        action="team.created",
        actor=principal_actor(principal),
        resource=f"team:{team.id}",
        decision="allow",
        reason=team.name,
        detail={"members": len(payload.members), "supervisor": payload.supervisor_agent_id},
    )
    db.commit()
    db.refresh(team)
    return _team_read(db, team)


@router.get("/teams/{team_id}", response_model=TeamRead, responses=_ERRORS, summary="团队详情")
def get_team(
    team_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _team_read(db, get_or_404(db, Team, team_id, "团队"))


@router.patch("/teams/{team_id}", response_model=TeamRead, responses=_ERRORS, summary="更新团队")
def update_team(
    team_id: str,
    payload: TeamUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    team = get_or_404(db, Team, team_id, "团队")
    teams.update_team(
        db,
        team,
        name=payload.name,
        description=payload.description,
        supervisor_agent_id=payload.supervisor_agent_id,
        members=[item.model_dump() for item in payload.members] if payload.members else None,
        max_concurrency=payload.max_concurrency,
        max_runs_per_batch=payload.max_runs_per_batch,
        token_budget_per_batch=payload.token_budget_per_batch,
        cost_budget_micros_per_batch=payload.cost_budget_micros_per_batch,
        aggregation_strategy=payload.aggregation_strategy,
    )
    AuditService(db).record(
        action="team.updated",
        actor=principal_actor(principal),
        resource=f"team:{team_id}",
        decision="allow",
        reason=team.name,
        detail={"fields": sorted(payload.model_fields_set)},
    )
    db.commit()
    db.refresh(team)
    return _team_read(db, team)


@router.delete(
    "/teams/{team_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
    summary="删除团队",
)
def delete_team(
    team_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """删除团队**不删除会话**：历史对话照常可读，只是不再注入团队清单。"""
    team = get_or_404(db, Team, team_id, "团队")
    for conversation in db.scalars(select(Conversation).where(Conversation.team_id == team_id)).all():
        conversation.team_id = None
    teams.delete_team(db, team)
    AuditService(db).record(
        action="team.deleted",
        actor=principal_actor(principal),
        resource=f"team:{team_id}",
        decision="allow",
        reason=team.name,
    )
    db.commit()
    return None


@router.post(
    "/teams/{team_id}/runs",
    response_model=SendMessageResponse | ApprovalPending,
    responses={**_ERRORS, 202: {"model": ApprovalPending, "description": "等待人工审批"}},
    summary="与团队协调者对话（自动建团队会话）",
)
async def run_team(
    team_id: str,
    payload: TeamRun,
    response: Response,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """给协调者发一条消息；不给 `conversation_id` 就新建一个绑定该团队的会话。

    这不是「新的执行引擎」：只是把会话绑定到团队，运行时因此注入成员清单，
    并且网关只允许 spawn_subagent 派给成员。
    """
    team = get_or_404(db, Team, team_id, "团队")
    supervisor = get_or_404(db, Agent, team.supervisor_agent_id, "协调者 Agent")

    if payload.conversation_id:
        _board_run(db, principal, team_id, payload.conversation_id)
        conversation = get_or_404(db, Conversation, payload.conversation_id, "Conversation")
        if conversation.team_id != team.id:
            raise AppError(ErrorCode.VALIDATION_ERROR, "该会话不属于这个团队", status_code=422)
        if conversation.agent_id != supervisor.id:
            raise AppError(ErrorCode.VALIDATION_ERROR, "该会话的 Agent 不是团队协调者", status_code=422)
    else:
        conversation = Conversation(
            agent_id=supervisor.id,
            title=f"团队：{team.name}",
            team_id=team.id,
        )
        db.add(conversation)
        db.flush()

    enforce_run_quota(db, principal.key_id)
    prepared = await prepare_message_content(MessageCreate(content=payload.message))
    if prepared.image_urls:
        require_vision_route(supervisor.model)

    run_id = job_run.get() or f"run_{uuid4().hex}"
    token = run_id_var.set(run_id)
    try:
        user_message, assistant_message = await AgentRuntime().respond(
            db, conversation, prepared.content, image_urls=prepared.image_urls
        )
    except ApprovalRequired as exc:
        db.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        approval = db.get(ToolApproval, exc.approval_id)
        if approval is not None:
            return ApprovalPending(
                run_id=exc.run_id,
                approval_id=exc.approval_id,
                tool=exc.tool_name,
                **pending_info(approval),
            )
        return ApprovalPending(run_id=exc.run_id, approval_id=exc.approval_id, tool=exc.tool_name)
    except AppError:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise AppError(ErrorCode.INTERNAL_ERROR, "团队运行失败", status_code=500) from exc
    finally:
        run_id_var.reset(token)

    AuditService(db).record(
        action="team.run",
        actor=principal_actor(principal),
        resource=f"team:{team_id}",
        decision="allow",
        reason="团队运行",
        detail={"run_id": run_id, "conversation_id": conversation.id},
    )
    db.commit()
    return SendMessageResponse.from_orm_messages(
        run_id=run_id,
        user_message=user_message,
        assistant_message=assistant_message,
    )


@router.get("/teams/{team_id}/readiness", dependencies=[Depends(require_permission(READ))])
def team_readiness(
    team_id: str, principal: Principal = Depends(require_permission(WRITE_AGENTS)), db: Session = Depends(get_db)
) -> dict:
    team = get_or_404(db, Team, team_id, "团队")
    host = get_or_404(db, Agent, team.supervisor_agent_id, "协调者")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=host)
    members = abac.visible(
        db, principal, action="read", resource_type="agent", items=[a for _, a in teams.member_agents(db, team.id)]
    )
    tools = [
        tool
        for tool in ToolRegistry(db).list_enabled()
        if tool.execution_type == "builtin" and tool.name in NAMES | {"spawn_subagent", "spawn_subagents"}
    ]
    policy = PolicyEngine(db)
    access = {}
    for agent in [host, *members]:
        access[agent.id] = [
            tool.name
            for tool in tools
            if permits(agent, tool.name)
            and policy.evaluate_tool(agent_id=agent.id, tool=tool, team_dispatch=agent.id == host.id).allowed
        ]
    return {"access": access}
