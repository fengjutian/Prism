"""治理能力：语义缓存管理 + Prompt 防火墙策略。

两条能力都默认关闭；这里的接口只负责「开/关、配置、看命中」。
真正的读写发生在运行时（`services/agents/semantic_cache.py` / `services/governance/guardrails.py`）。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import Agent, GuardrailEvent, GuardrailPolicy, now_utc
from app.schemas.dto import (
    GuardrailDirection,
    GuardrailEventRead,
    GuardrailPolicyCreate,
    GuardrailPolicyRead,
    GuardrailPolicyUpdate,
    SemanticCacheStatsRead,
)
from app.services.agents import semantic_cache
from app.services.audit.service import AuditService
from app.services.governance import guardrails
from app.services.governance.semantic_injection import semantic_status

router = APIRouter(prefix="/api/v1", tags=["governance"])


# ------------------------------------------------------------ 语义缓存


@router.get(
    "/agents/{agent_id}/semantic-cache",
    response_model=SemanticCacheStatsRead,
)
def cache_stats(
    agent_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    return semantic_cache.stats(db, agent_id)


@router.delete(
    "/agents/{agent_id}/semantic-cache",
    status_code=status.HTTP_204_NO_CONTENT,
)
def clear_cache(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    get_or_404(db, Agent, agent_id, "Agent")
    removed = semantic_cache.clear(db, agent_id)
    AuditService(db).record(
        action="semantic_cache.clear",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="清空语义缓存",
        detail={"removed": removed},
    )
    db.commit()


# ------------------------------------------------------------ Prompt 防火墙


@router.get("/guardrails/presets")
def guardrail_presets(_principal: Principal = Depends(require_permission(READ))):
    """创建策略时的起点；返回的是常量，不是运行中的策略。"""
    return {"presets": guardrails.PRESET_RULES}


@router.get("/guardrails/policies", response_model=list[GuardrailPolicyRead])
def list_guardrail_policies(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return db.scalars(select(GuardrailPolicy).order_by(GuardrailPolicy.created_at.desc())).all()


def _checked_rules(rules: list[dict]) -> list[dict[str, str]]:
    try:
        return guardrails.validate_rules(rules)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _model_parts(payload: GuardrailPolicyCreate) -> tuple[list[dict], dict, str]:
    if payload.direction not in ("input", "output"):
        raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 只支持 input / output", status_code=422)
    if payload.action not in ("block", "log"):
        raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 只支持 block / log 动作", status_code=422)
    try:
        config = guardrails.validate_model_config(payload.config)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    model = payload.model.strip() or settings.model_name
    if not model:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "模型 rail 必须指定 model，或在服务端配置 MODEL_NAME",
            status_code=422,
        )
    return [], config, model


@router.post(
    "/guardrails/policies",
    response_model=GuardrailPolicyRead,
    status_code=status.HTTP_201_CREATED,
)
def create_guardrail_policy(
    payload: GuardrailPolicyCreate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    if payload.kind == "model":
        rules, config, model = _model_parts(payload)
    else:
        rules = _checked_rules(payload.rules)
        config, model = {}, ""
    if db.scalar(select(GuardrailPolicy.id).where(GuardrailPolicy.name == payload.name)):
        raise AppError(ErrorCode.CONFLICT, "同名策略已存在", status_code=409)
    policy = GuardrailPolicy(
        name=payload.name,
        direction=payload.direction,
        action=payload.action,
        kind=payload.kind,
        rules=rules,
        config=config,
        model=model,
        timeout_seconds=payload.timeout_seconds,
        failure_policy=payload.failure_policy,
        enabled=payload.enabled,
    )
    db.add(policy)
    db.flush()
    AuditService(db).record(
        action="guardrail.policy.create",
        actor=principal_actor(principal),
        resource=f"guardrail:{policy.id}",
        decision="allow",
        reason="创建内容审核策略",
        detail={
            "name": policy.name,
            "direction": policy.direction,
            "action": policy.action,
            "kind": policy.kind,
        },
    )
    db.commit()
    db.refresh(policy)
    return policy


@router.patch("/guardrails/policies/{policy_id}", response_model=GuardrailPolicyRead)
def update_guardrail_policy(
    policy_id: str,
    payload: GuardrailPolicyUpdate,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    policy = get_or_404(db, GuardrailPolicy, policy_id, "GuardrailPolicy")
    data = payload.model_dump(exclude_unset=True)
    if policy.kind == "model":
        if "rules" in data:
            raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 不使用 rules", status_code=422)
        final_direction = data.get("direction", policy.direction)
        if final_direction not in ("input", "output"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 只支持 input / output", status_code=422)
        final_action = data.get("action", policy.action)
        if final_action not in ("block", "log"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "模型 rail 只支持 block / log 动作", status_code=422)
        if "config" in data and data["config"] is not None:
            try:
                data["config"] = guardrails.validate_model_config(data["config"])
            except ValueError as exc:
                raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    else:
        if "rules" in data and data["rules"] is not None:
            data["rules"] = _checked_rules(data["rules"])
        if data.get("config"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "正则 rail 不使用 config", status_code=422)
        if data.get("model"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "正则 rail 不使用 model", status_code=422)
    for key, value in data.items():
        setattr(policy, key, value)
    db.flush()
    AuditService(db).record(
        action="guardrail.policy.update",
        actor=principal_actor(principal),
        resource=f"guardrail:{policy.id}",
        decision="allow",
        reason="修改内容审核策略",
        detail={"fields": sorted(data)},
    )
    db.commit()
    db.refresh(policy)
    return policy


@router.get("/guardrails/rail-types")
def guardrail_rail_types(_principal: Principal = Depends(require_permission(READ))):
    """声明式 rail 的种类与阶段；界面与集成方据此构造策略。"""
    return {
        "stages": guardrails.STAGES,
        "actions": sorted(guardrails.ACTIONS),
        "failure_policies": ["fail_closed", "fail_open"],
        "kinds": {
            "regex": {"directions": sorted(guardrails.DIRECTIONS), "requires": ["rules"]},
            "model": {"directions": sorted(guardrails._MODEL_DIRECTIONS), "requires": ["model", "config.prompt"]},
        },
        "async_only": ["model"],
    }


@router.delete(
    "/guardrails/policies/{policy_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_guardrail_policy(
    policy_id: str,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
):
    policy = get_or_404(db, GuardrailPolicy, policy_id, "GuardrailPolicy")
    db.execute(delete(GuardrailEvent).where(GuardrailEvent.policy_id == policy_id))
    db.delete(policy)
    AuditService(db).record(
        action="guardrail.policy.delete",
        actor=principal_actor(principal),
        resource=f"guardrail:{policy_id}",
        decision="allow",
        reason="删除内容审核策略",
    )
    db.commit()


@router.get("/guardrails/events")
def list_guardrail_events(
    limit: int = Query(50, ge=1, le=200),
    direction: str | None = Query(None),
    semantic_only: bool = Query(False),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    query = select(GuardrailEvent).order_by(GuardrailEvent.created_at.desc()).limit(limit)
    if direction in guardrails.DIRECTIONS or direction == "task_scope":
        query = query.where(GuardrailEvent.direction == direction)
    if semantic_only:
        query = query.where(GuardrailEvent.policy_id.is_(None), GuardrailEvent.rule.like("semantic.%"))
    items = db.scalars(query).all()
    return {"items": [GuardrailEventRead.model_validate(item) for item in items]}


@router.get("/guardrails/stats")
def guardrail_stats(
    days: int = Query(7, ge=1, le=90),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    event = GuardrailEvent
    since = now_utc() - timedelta(days=days)
    rows = db.execute(
        select(event.direction, event.action, func.count())
        .where(event.tenant_id == principal.tenant_id, event.created_at >= since)
        .group_by(event.direction, event.action)
    )
    directions: dict[str, int] = {}
    actions: dict[str, int] = {}
    risk = {"high": 0, "medium": 0, "low": 0}
    for direction, action, count in rows:
        directions[direction] = directions.get(direction, 0) + count
        actions[action] = actions.get(action, 0) + count
        risk[{"block": "high", "redact": "medium"}.get(action, "low")] += count
    return {
        "semantic": semantic_status(),
        "semantic_hits": db.scalar(
            select(func.count())
            .select_from(event)
            .where(
                event.tenant_id == principal.tenant_id,
                event.created_at >= since,
                event.policy_id.is_(None),
                event.rule.like("semantic.%"),
            )
        ),
        "days": days,
        "total": sum(risk.values()),
        "directions": directions,
        "actions": actions,
        "risk": risk,
        "injection_mode": settings.prompt_injection_mode,
        "policies_enabled": settings.guardrail_enabled,
        "audit_enabled": settings.guardrail_audit_enabled,
    }


class GuardrailSimulation(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    direction: GuardrailDirection = "knowledge"
    level: Literal["L1", "L2", "L3", "L4"] = "L1"


@router.post("/guardrails/simulate")
async def simulate_guardrails(
    payload: GuardrailSimulation,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    if not payload.text.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "请输入待检测文本", status_code=422)
    result = await guardrails.acheck(
        db,
        payload.text,
        payload.direction,
        simulate=True,
        sensitivity_level=payload.level if payload.direction in guardrails.SURFACES else None,
    )
    return {
        "action": result.action,
        "hits": [{"rule": hit.rule, "action": hit.action, "policy": hit.policy_name} for hit in result.hits],
        "semantic": result.semantic,
        "trace": result.trace,
        "threshold": settings.prompt_semantic_threshold,
    }
