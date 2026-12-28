"""目标计划：进度查询与跨会话交接。

计划表是**交接的锚点**：事件流（`task.goal_plan`）只属于那一次 run，
新会话读不到它，所以另存一份最新计划（见 `app/services/agents/planning/goal_plans.py`）。

这里的三个端点对应 backlog 232「新会话继承目标、已确认成果、未完成步骤和限制」：

- `GET /goal-plans`：本租户里我能看到的计划（会话可见性按 ABAC 过滤）；
- `GET /goal-plans/{plan_id}`：计划本体 + 交接包；
- `POST /goal-plans/{plan_id}/handoff`：把计划交给另一个会话。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, require_permission
from app.api.helpers import count_rows, get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Conversation, GoalPlan
from app.schemas.dto import (
    ErrorEnvelope,
    GoalPlanDetail,
    GoalPlanHandoffCreate,
    GoalPlanHandoffRead,
    GoalPlanRead,
    Page,
    as_read,
)
from app.services.agents.planning import goal_plans
from app.services.governance import abac

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "状态冲突"},
}

router = APIRouter(prefix="/api/v1", tags=["goal-plans"], dependencies=[Depends(get_principal)])


def _read_plan(db: Session, principal: Principal, plan_id: str) -> GoalPlan:
    """读计划，并按会话可见性校验。

    计划属于某个会话，所以「能读到会话」才谈得上「能读到计划」——
    否则就出现了「能看到运行记录、却看不到计划」的权限裂缝。
    """
    row = goal_plans.find(db, plan_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "目标计划不存在", status_code=404)
    if row.conversation_id:
        conversation = db.get(Conversation, row.conversation_id)
        if conversation is not None:
            abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
        elif abac.conversation_read_filter(db, principal, GoalPlan.conversation_id):
            raise AppError(ErrorCode.NOT_FOUND, "目标计划不存在", status_code=404)
    return row


@router.get("/goal-plans", response_model=Page[GoalPlanRead])
def list_goal_plans(
    conversation_id: str | None = Query(default=None, max_length=36),
    status: str | None = Query(default=None, max_length=20),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """计划列表：按归属会话过滤，会话可见性按 ABAC 判定。"""
    conditions = []
    conversation_filter = abac.conversation_read_filter(db, principal, GoalPlan.conversation_id)
    if conversation_filter:
        conditions.append(or_(GoalPlan.conversation_id.is_(None), *conversation_filter))
    if conversation_id:
        conditions.append(GoalPlan.conversation_id == conversation_id)
    if status:
        conditions.append(GoalPlan.status == status)

    total = count_rows(db, GoalPlan, *conditions)
    statement = select(GoalPlan)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(GoalPlan.updated_at.desc(), GoalPlan.id).limit(limit).offset(offset)
    ).all()
    return Page[GoalPlanRead](items=as_read(GoalPlanRead, items), total=total, limit=limit, offset=offset)


@router.get("/goal-plans/{plan_id}", response_model=GoalPlanDetail)
def get_goal_plan(
    plan_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """计划详情：本体 + 交接包。"""
    row = _read_plan(db, principal, plan_id)
    summary = as_read(GoalPlanRead, [row])[0]
    return GoalPlanDetail(
        **summary.model_dump(),
        plan=row.plan if isinstance(row.plan, dict) else {},
        handoff=goal_plans.handoff_package(row),
    )


@router.post("/goal-plans/{plan_id}/handoff", response_model=GoalPlanHandoffRead)
def handoff_goal_plan(
    plan_id: str,
    payload: GoalPlanHandoffCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """把计划交给另一个会话。

    目标会话必须存在，而且当前身份要能读它——交接就是把「接着做」这件事
    放到那个会话里去，不能把它指到一个看不见的地方。
    """
    row = _read_plan(db, principal, plan_id)
    target = get_or_404(db, Conversation, payload.conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=target)
    package = goal_plans.handoff(db, row, target.id)
    db.commit()
    return GoalPlanHandoffRead(**package)
