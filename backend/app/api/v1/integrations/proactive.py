"""主动关怀策略、事件、复核、撤销与反馈 API。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import ProactiveDecision, ProactivePolicy
from app.services.proactive import service

router = APIRouter(prefix="/api/v1/proactive", tags=["proactive"], dependencies=[Depends(get_principal)])


class PolicyCreate(BaseModel):
    agent_id: str
    channel_id: str
    name: str
    event_type: str
    external_user_id: str
    message_template: str
    conditions: dict[str, Any] = Field(default_factory=dict)
    delivery_mode: Literal["review", "auto"] = "review"
    timezone: str = "UTC"
    quiet_start: str = "22:00"
    quiet_end: str = "08:00"
    min_interval_minutes: int = Field(default=240, ge=0, le=43200)
    daily_limit: int = Field(default=2, ge=1, le=100)
    dedupe_window_minutes: int = Field(default=1440, ge=1, le=43200)
    enabled: bool = False


class PolicyEnabledUpdate(BaseModel):
    enabled: bool


class PolicyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    agent_id: str
    channel_id: str
    name: str
    event_type: str
    external_user_id: str
    message_template: str
    conditions: dict[str, Any]
    delivery_mode: str
    timezone: str
    quiet_start: str
    quiet_end: str
    min_interval_minutes: int
    daily_limit: int
    dedupe_window_minutes: int
    enabled: bool
    created_at: datetime
    updated_at: datetime


class EventCreate(BaseModel):
    event_key: str
    event_type: str
    subject_user_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class EventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    event_key: str
    event_type: str
    subject_user_id: str
    payload: dict[str, Any]
    status: str
    created_at: datetime
    processed_at: datetime | None


class DecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    policy_id: str
    event_id: str
    status: str
    explanation: str
    rendered_message: str
    feedback: str
    error: str
    created_at: datetime
    sent_at: datetime | None
    cancelled_at: datetime | None


class EvaluationRead(BaseModel):
    event: EventRead
    decisions: list[DecisionRead]


class FeedbackCreate(BaseModel):
    feedback: Literal["helpful", "not_helpful", "too_frequent", "irrelevant"]


@router.post("/policies", response_model=PolicyRead, status_code=status.HTTP_201_CREATED)
def create_policy(
    payload: PolicyCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> ProactivePolicy:
    return service.create_policy(db, actor=principal_actor(principal), **payload.model_dump())


@router.get("/policies", response_model=list[PolicyRead])
def list_policies(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> list[ProactivePolicy]:
    return service.list_policies(db)


@router.patch("/policies/{policy_id}/enabled", response_model=PolicyRead)
def set_policy_enabled(
    policy_id: str,
    payload: PolicyEnabledUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> ProactivePolicy:
    return service.set_policy_enabled(db, policy_id, payload.enabled, actor=principal_actor(principal))


@router.post("/events/evaluate", response_model=EvaluationRead, status_code=status.HTTP_201_CREATED)
async def evaluate_event(
    payload: EventCreate,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> EvaluationRead:
    event = service.emit_event(db, **payload.model_dump())
    decisions = [] if event.status != "queued" else service.evaluate_event(db, event)
    for decision in decisions:
        if decision.status == "approved":
            await service.deliver_decision(db, decision.id, actor=principal_actor(_principal))
    return EvaluationRead(
        event=EventRead.model_validate(event),
        decisions=[DecisionRead.model_validate(item) for item in decisions],
    )


@router.get("/decisions", response_model=list[DecisionRead])
def list_decisions(
    limit: int = Query(default=100, ge=1, le=200),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> list[ProactiveDecision]:
    return service.list_decisions(db, limit=limit)


@router.post("/decisions/{decision_id}/send", response_model=DecisionRead)
async def send_decision(
    decision_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> ProactiveDecision:
    return await service.deliver_decision(db, decision_id, actor=principal_actor(principal))


@router.post("/decisions/{decision_id}/cancel", response_model=DecisionRead)
def cancel_decision(
    decision_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> ProactiveDecision:
    return service.cancel_decision(db, decision_id, actor=principal_actor(principal))


@router.post("/decisions/{decision_id}/feedback", response_model=DecisionRead)
def record_feedback(
    decision_id: str,
    payload: FeedbackCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> ProactiveDecision:
    return service.record_feedback(db, decision_id, payload.feedback, actor=principal_actor(principal))
