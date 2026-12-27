"""治理端点：Prompt 防火墙的事件、统计与模拟。

从 `governance.py` 拆出来的——策略 CRUD 在那里，这里只管「发生了什么」。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import GuardrailEvent, GuardrailPolicy, now_utc
from app.schemas.dto import GuardrailDirection, GuardrailEventRead
from app.services.governance import guardrails
from app.services.governance.semantic_injection import semantic_status

router = APIRouter(prefix="/api/v1", tags=["governance"])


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
    evidence: dict[str, str] | None = None
    question: str = Field(default="", max_length=8000)


@router.post("/guardrails/simulate")
async def simulate_guardrails(
    payload: GuardrailSimulation,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    if not payload.text.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "请输入待检测文本", status_code=422)
    # 模型 / grounding rail 的模拟会真实调用网关（计费）；本地规则模拟仍只要 READ。
    if settings.guardrail_enabled:
        uses_model = db.scalar(
            select(GuardrailPolicy.id)
            .where(
                GuardrailPolicy.enabled.is_(True),
                GuardrailPolicy.direction == payload.direction,
                GuardrailPolicy.kind.in_(("model", "grounding")),
            )
            .limit(1)
        )
        if uses_model is not None and not principal.can(WRITE_POLICY):
            raise AppError(
                ErrorCode.FORBIDDEN,
                "该方向配置了模型 rail，模拟需要 write:policy 权限",
                status_code=403,
            )
    result = await guardrails.acheck(
        db,
        payload.text,
        payload.direction,
        simulate=True,
        sensitivity_level=payload.level if payload.direction in guardrails.SURFACES else None,
        evidence=payload.evidence,
        question=payload.question,
    )
    return {
        "action": result.action,
        "hits": [{"rule": hit.rule, "action": hit.action, "policy": hit.policy_name} for hit in result.hits],
        "semantic": result.semantic,
        "trace": result.trace,
        "threshold": settings.prompt_semantic_threshold,
    }
