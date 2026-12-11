"""数据留存策略接口（V0.5 P1 / FR-7）。

策略是**租户级**的：哪些类别、保留多少天、是否启用。清理本身由后台循环执行
（`RETENTION_SWEEP_ENABLED`），这里只负责读写策略，不提供"立即清理"按钮——
一次性删除是不可逆操作，做成按钮只会让它在某次误点里发生。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.schemas.dto import (
    ErrorEnvelope,
    RetentionPoliciesRead,
    RetentionPolicyRead,
    RetentionPolicyUpdate,
)
from app.services.governance import retention

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    422: {"model": ErrorEnvelope, "description": "类别或天数不合法"},
}

router = APIRouter(
    prefix="/api/v1",
    tags=["retention"],
    dependencies=[Depends(get_principal)],
)


@router.get(
    "/retention/policies",
    response_model=RetentionPoliciesRead,
    responses=_ERRORS,
    summary="数据留存策略",
)
def list_retention_policies(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出全部类别的生效策略。没有配置行的类别按「关闭、0 天」返回。"""
    return RetentionPoliciesRead(
        items=[RetentionPolicyRead(**item) for item in retention.effective_policies(db).values()]
    )


@router.put(
    "/retention/policies/{data_class}",
    response_model=RetentionPolicyRead,
    responses=_ERRORS,
    summary="更新数据留存策略",
)
def update_retention_policy(
    data_class: str,
    payload: RetentionPolicyUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    row = retention.upsert_policy(
        db,
        data_class=data_class,
        days=payload.days,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )
    return RetentionPolicyRead(
        data_class=row.data_class,
        label=retention.LABELS[row.data_class],
        days=row.days,
        enabled=row.enabled,
        updated_at=row.updated_at,
    )
