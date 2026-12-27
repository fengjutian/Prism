"""动态按命令出口规则接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import EgressCommandRule
from app.schemas.dto import (
    EgressCommandRuleCreate,
    EgressCommandRuleRead,
    EgressCommandRulesRead,
    EgressCommandRuleUpdate,
    ErrorEnvelope,
)
from app.services.execution import egress_command_rules as rules

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "规则不存在"},
    409: {"model": ErrorEnvelope, "description": "动态规则未启用或与静态命令规则冲突"},
    422: {"model": ErrorEnvelope, "description": "规则内容不合法"},
}

router = APIRouter(
    tags=["egress"],
    dependencies=[Depends(get_principal)],
)


def _read(row: EgressCommandRule) -> EgressCommandRuleRead:
    return EgressCommandRuleRead(
        id=row.id,
        tool_name=row.tool_name,
        command_prefix=row.command_prefix,
        allowlist=rules.split_allowlist(row.allowlist),
        enabled=row.enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get(
    "/egress-command-rules",
    response_model=EgressCommandRulesRead,
    responses=_ERRORS,
    summary="列出动态出口命令规则",
)
def list_egress_command_rules(
    tool_name: str | None = None,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return EgressCommandRulesRead(items=[_read(row) for row in rules.list_rules(db, tool_name=tool_name)])


@router.post(
    "/egress-command-rules",
    response_model=EgressCommandRuleRead,
    responses=_ERRORS,
    status_code=201,
    summary="创建动态出口命令规则",
)
def create_egress_command_rule(
    payload: EgressCommandRuleCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    row = rules.create_rule(
        db,
        tool_name=payload.tool_name,
        command_prefix=payload.command_prefix,
        allowlist=payload.allowlist,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )
    return _read(row)


@router.patch(
    "/egress-command-rules/{rule_id}",
    response_model=EgressCommandRuleRead,
    responses=_ERRORS,
    summary="更新动态出口命令规则",
)
def update_egress_command_rule(
    rule_id: str,
    payload: EgressCommandRuleUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    if payload.allowlist is None and payload.enabled is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, "至少需要更新 allowlist 或 enabled", status_code=422)
    row = rules.update_rule(
        db,
        rule_id=rule_id,
        allowlist=payload.allowlist,
        enabled=payload.enabled,
        actor=principal_actor(principal),
    )
    return _read(row)


@router.delete(
    "/egress-command-rules/{rule_id}",
    responses=_ERRORS,
    status_code=204,
    summary="删除动态出口命令规则",
)
def delete_egress_command_rule(
    rule_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    rules.delete_rule(db, rule_id=rule_id, actor=principal_actor(principal))
    return Response(status_code=204)
