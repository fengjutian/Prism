"""审批链（多级审批）的配置接口。

一条流程是若干**串行**步骤；工具或策略规则引用它之后，一次工具调用要按顺序
经过每一步审批。写操作要求 `write:policy`：改审批链等于改「谁能放行危险动作」，
和策略规则是同一档权限。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, ROLES, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import (
    ApprovalFlow,
    ApprovalFlowStep,
    PolicyRule,
    ToolDefinition,
    User,
    now_utc,
)
from app.schemas.dto import (
    ApprovalFlowCreate,
    ApprovalFlowRead,
    ApprovalFlowStepRead,
    ApprovalFlowUpdate,
    ErrorEnvelope,
)
from app.services.audit.service import AuditService

logger = logging.getLogger(__name__)

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "名称冲突或仍被引用"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["approval-flows"])


def _read(db: Session, flow: ApprovalFlow) -> ApprovalFlowRead:
    steps = db.scalars(
        select(ApprovalFlowStep)
        .where(ApprovalFlowStep.flow_id == flow.id)
        .order_by(ApprovalFlowStep.seq)
    ).all()
    return ApprovalFlowRead(
        id=flow.id,
        name=flow.name,
        description=flow.description,
        enabled=flow.enabled,
        steps=[
            ApprovalFlowStepRead(
                seq=row.seq,
                title=row.title,
                required_roles=list(row.required_roles or []),
                required_user_ids=list(row.required_user_ids or []),
            )
            for row in steps
        ],
        created_at=flow.created_at,
        updated_at=flow.updated_at,
    )


def _validate_steps(db: Session, steps) -> None:
    for step in steps:
        unknown = [role for role in step.required_roles if role not in ROLES]
        if unknown:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"未知角色：{', '.join(unknown)}",
                status_code=422,
                details={"allowed_roles": sorted(ROLES)},
            )
        for user_id in step.required_user_ids:
            if db.get(User, user_id) is None:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"用户不存在：{user_id}",
                    status_code=422,
                )


def _replace_steps(db: Session, flow: ApprovalFlow, steps) -> None:
    for row in db.scalars(
        select(ApprovalFlowStep).where(ApprovalFlowStep.flow_id == flow.id)
    ).all():
        db.delete(row)
    db.flush()
    for index, step in enumerate(steps, start=1):
        db.add(
            ApprovalFlowStep(
                flow_id=flow.id,
                seq=index,
                title=step.title or f"第 {index} 级审批",
                required_roles=list(step.required_roles),
                required_user_ids=list(step.required_user_ids),
            )
        )
    db.flush()


@router.get("/approval-flows", response_model=list[ApprovalFlowRead], responses=_ERRORS)
def list_approval_flows(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    flows = db.scalars(
        select(ApprovalFlow).order_by(ApprovalFlow.name, ApprovalFlow.id)
    ).all()
    return [_read(db, flow) for flow in flows]


@router.get("/approval-flows/{flow_id}", response_model=ApprovalFlowRead, responses=_ERRORS)
def get_approval_flow(
    flow_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _read(db, get_or_404(db, ApprovalFlow, flow_id, "审批链"))


@router.post(
    "/approval-flows",
    response_model=ApprovalFlowRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_approval_flow(
    payload: ApprovalFlowCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    if db.scalar(select(ApprovalFlow.id).where(ApprovalFlow.name == payload.name)):
        raise AppError(ErrorCode.CONFLICT, "同名审批链已存在", status_code=409)
    _validate_steps(db, payload.steps)

    flow = ApprovalFlow(
        name=payload.name,
        description=payload.description,
        enabled=payload.enabled,
    )
    db.add(flow)
    db.flush()
    _replace_steps(db, flow, payload.steps)
    AuditService(db).record(
        action="approval_flow.create",
        actor=principal_actor(principal),
        resource=f"approval_flow:{flow.id}",
        decision="allow",
        reason="创建审批链",
        detail={"name": flow.name, "steps": len(payload.steps)},
    )
    db.commit()
    db.refresh(flow)
    return _read(db, flow)


@router.patch(
    "/approval-flows/{flow_id}", response_model=ApprovalFlowRead, responses=_ERRORS
)
def update_approval_flow(
    flow_id: str,
    payload: ApprovalFlowUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    flow = get_or_404(db, ApprovalFlow, flow_id, "审批链")
    if payload.name is not None and payload.name != flow.name:
        if db.scalar(select(ApprovalFlow.id).where(ApprovalFlow.name == payload.name)):
            raise AppError(ErrorCode.CONFLICT, "同名审批链已存在", status_code=409)
        flow.name = payload.name
    if payload.description is not None:
        flow.description = payload.description
    if payload.enabled is not None:
        flow.enabled = payload.enabled
    if payload.steps is not None:
        _validate_steps(db, payload.steps)
        _replace_steps(db, flow, payload.steps)
    flow.updated_at = now_utc()
    AuditService(db).record(
        action="approval_flow.update",
        actor=principal_actor(principal),
        resource=f"approval_flow:{flow.id}",
        decision="allow",
        reason="修改审批链",
        detail={"changed_fields": sorted(payload.model_fields_set)},
    )
    db.commit()
    db.refresh(flow)
    return _read(db, flow)


@router.delete(
    "/approval-flows/{flow_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_approval_flow(
    flow_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    flow = get_or_404(db, ApprovalFlow, flow_id, "审批链")
    used_by_tool = db.scalar(
        select(ToolDefinition.id).where(ToolDefinition.approval_flow_id == flow_id).limit(1)
    )
    used_by_rule = db.scalar(
        select(PolicyRule.id).where(PolicyRule.approval_flow_id == flow_id).limit(1)
    )
    if used_by_tool is not None or used_by_rule is not None:
        raise AppError(
            ErrorCode.CONFLICT,
            "审批链仍被工具或策略规则引用，不能删除",
            status_code=409,
        )
    AuditService(db).record(
        action="approval_flow.delete",
        actor=principal_actor(principal),
        resource=f"approval_flow:{flow.id}",
        decision="allow",
        reason="删除审批链",
        detail={"name": flow.name},
    )
    for row in db.scalars(
        select(ApprovalFlowStep).where(ApprovalFlowStep.flow_id == flow.id)
    ).all():
        db.delete(row)
    db.delete(flow)
    db.commit()
    return None
