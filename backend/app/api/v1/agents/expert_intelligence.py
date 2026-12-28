from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.core.security import READ, Principal
from app.db.session import get_db
from app.models.entities import ExpertPerformanceEvent
from app.services.agents.collaboration.expert_intelligence import recommend, scorecards

router = APIRouter(
    prefix="/api/v1/expert-intelligence",
    tags=["expert-intelligence"],
    dependencies=[Depends(get_principal)],
)


class ExpertScorecardRead(BaseModel):
    agent_id: str
    agent_name: str
    samples: int
    accepted_rate: float
    average_quality: float
    retry_rate: float
    review_rate: float
    average_duration_ms: int
    score: float
    confidence: float


class ExpertEventRead(BaseModel):
    id: str
    agent_id: str
    reviewer_agent_id: str | None
    run_id: str
    task_risk: str
    quality_score: int
    accepted: bool
    retried: bool
    reviewed: bool
    expert_runs: int
    duration_ms: int
    failure_codes: list[str]
    created_at: datetime

    model_config = {"from_attributes": True}


class ExpertEventPage(BaseModel):
    items: list[ExpertEventRead]
    total: int


@router.get("/scorecards", response_model=list[ExpertScorecardRead])
def list_scorecards(
    days: int = Query(90, ge=1, le=365),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return scorecards(db, days=days)


@router.get("/recommendations", response_model=list[ExpertScorecardRead])
def recommendations(
    days: int = Query(90, ge=1, le=365),
    limit: int = Query(5, ge=1, le=20),
    task: str | None = Query(None, max_length=2000),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return recommend(db, days=days, limit=limit, task=task)


@router.get("/events", response_model=ExpertEventPage)
def list_events(
    agent_id: str | None = None,
    accepted: bool | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = []
    if agent_id:
        conditions.append(ExpertPerformanceEvent.agent_id == agent_id)
    if accepted is not None:
        conditions.append(ExpertPerformanceEvent.accepted == accepted)
    total = db.scalar(select(func.count()).select_from(ExpertPerformanceEvent).where(*conditions)) or 0
    items = [
        ExpertEventRead.model_validate(item)
        for item in db.scalars(
            select(ExpertPerformanceEvent)
            .where(*conditions)
            .order_by(ExpertPerformanceEvent.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ]
    return ExpertEventPage(items=items, total=total)
