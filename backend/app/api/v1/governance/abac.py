"""资源级授权（ABAC）规则的管理与自检接口。

规则是安全配置，写操作要求 `write:policy`（只有 admin 有）；读也走 `read`
即可——规则里不该有凭据，只该有「谁能访问哪类资源」的判断条件。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import AbacRule, Agent, Conversation, KnowledgeBase, ToolArtifact, now_utc
from app.schemas.dto import (
    AbacCheckRequest,
    AbacCheckResult,
    AbacRuleCreate,
    AbacRuleRead,
    AbacRuleUpdate,
    ErrorEnvelope,
)
from app.services.audit.service import AuditService
from app.services.governance import abac

logger = logging.getLogger(__name__)

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "名称冲突"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["abac"])


@router.get("/abac/rules", response_model=list[AbacRuleRead], responses=_ERRORS)
def list_abac_rules(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(AbacRule).order_by(AbacRule.resource_type, AbacRule.priority, AbacRule.name)).all()
    return rows


@router.post(
    "/abac/rules",
    response_model=AbacRuleRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_abac_rule(
    payload: AbacRuleCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    exists = db.scalar(select(AbacRule.id).where(AbacRule.name == payload.name))
    if exists is not None:
        raise AppError(ErrorCode.CONFLICT, "同名 ABAC 规则已存在", status_code=409)
    rule = AbacRule(
        name=payload.name,
        description=payload.description,
        effect=payload.effect,
        resource_type=payload.resource_type,
        action=payload.action,
        subject_roles=payload.subject_roles,
        subject_user_ids=payload.subject_user_ids,
        match=payload.match,
        priority=payload.priority,
        enabled=payload.enabled,
    )
    db.add(rule)
    db.flush()
    AuditService(db).record(
        action="abac.rule.create",
        actor=principal_actor(principal),
        resource=f"abac_rule:{rule.id}",
        decision="allow",
        reason="创建资源级授权规则",
        detail={
            "name": rule.name,
            "effect": rule.effect,
            "resource_type": rule.resource_type,
            "action": rule.action,
        },
    )
    db.commit()
    db.refresh(rule)
    return rule


@router.patch("/abac/rules/{rule_id}", response_model=AbacRuleRead, responses=_ERRORS)
def update_abac_rule(
    rule_id: str,
    payload: AbacRuleUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    rule = get_or_404(db, AbacRule, rule_id, "ABAC 规则")
    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] != rule.name:
        duplicate = db.scalar(select(AbacRule.id).where(AbacRule.name == changes["name"]))
        if duplicate is not None:
            raise AppError(ErrorCode.CONFLICT, "同名 ABAC 规则已存在", status_code=409)
    for key, value in changes.items():
        setattr(rule, key, value)
    rule.updated_at = now_utc()
    AuditService(db).record(
        action="abac.rule.update",
        actor=principal_actor(principal),
        resource=f"abac_rule:{rule.id}",
        decision="allow",
        reason="修改资源级授权规则",
        detail={"changed_fields": sorted(changes)},
    )
    db.commit()
    db.refresh(rule)
    return rule


@router.delete("/abac/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS)
def delete_abac_rule(
    rule_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    rule = get_or_404(db, AbacRule, rule_id, "ABAC 规则")
    AuditService(db).record(
        action="abac.rule.delete",
        actor=principal_actor(principal),
        resource=f"abac_rule:{rule.id}",
        decision="allow",
        reason="删除资源级授权规则",
        detail={"name": rule.name},
    )
    db.delete(rule)
    db.commit()
    return None


@router.post("/abac/check", response_model=AbacCheckResult, responses=_ERRORS)
def check_abac(
    payload: AbacCheckRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """对某个具体资源做一次授权判定，给界面排障用。

    只读：不会写审计，也不改变任何状态。
    """
    model = {
        "agent": Agent,
        "knowledge_base": KnowledgeBase,
        "artifact": ToolArtifact,
        "conversation": Conversation,
    }[payload.resource_type]
    resource = db.get(model, payload.resource_id)
    if resource is None:
        raise AppError(ErrorCode.NOT_FOUND, "资源不存在", status_code=404)
    decision = abac.decide(
        db,
        principal,
        action=payload.action,
        resource_type=payload.resource_type,
        resource=resource,
    )
    return AbacCheckResult(
        allowed=decision.allowed,
        reason=decision.reason,
        enforced=decision.enforced,
        rule=decision.rule_name,
    )
