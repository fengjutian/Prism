"""Tenant-shared, immutable evaluation versions and their execution requests."""

from datetime import UTC, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.evals.alerts import destination, find_rule, muted
from app.models.entities import Agent, ApiKey, EvaluationJob, EvaluationSuite, now_utc
from app.models.evaluations import EvaluationAlert, EvaluationRule
from app.services.governance import abac
from app.services.scheduling.cron import CronError, next_run_expression


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class BatchExpect(StrictModel):
    run_status: Literal["succeeded"] = "succeeded"
    contains: list[str] = Field(default_factory=list)
    not_contains: list[str] = Field(default_factory=list)
    min_tool_calls: int | None = Field(default=None, ge=0)
    max_tool_calls: int | None = Field(default=None, ge=0)
    max_duration_ms: int | None = Field(default=None, ge=0)


class BatchCase(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=30000)
    allow_tools: list[str] = Field(default_factory=list, max_length=0)
    expect: BatchExpect


class SharedSuite(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    tools: list[str] = Field(default_factory=list, max_length=0)
    cases: list[BatchCase] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_cases(self):
        if len(self.model_dump_json()) > 500000 or not self.name.strip():
            raise ValueError("invalid_suite")
        if len({c.name.strip() for c in self.cases}) != len(self.cases):
            raise ValueError("duplicate_case")
        for case in self.cases:
            e = case.expect
            if not all(s.strip() for s in [case.name, case.prompt, *e.contains, *e.not_contains]):
                raise ValueError("empty_field")
            if e.max_tool_calls is not None and (e.min_tool_calls or 0) > e.max_tool_calls:
                raise ValueError("invalid_bounds")
        return self


class QueueRequest(StrictModel):
    suite_id: str = Field(min_length=1, max_length=36)
    agent_id: str = Field(min_length=1, max_length=36)
    threshold: int = Field(default=100, ge=1, le=100)
    schedule: str | None = Field(default=None, min_length=1, max_length=120)


def actor(principal: Principal = Depends(require_permission(WRITE_AGENTS))):
    if principal.impersonator or principal.is_anonymous:
        raise HTTPException(403, "evaluation_identity_required")
    return principal


router = APIRouter(prefix="/api/v1/evaluations", tags=["evaluations"], dependencies=[Depends(actor)])


class AlertSettings(StrictModel):
    enabled: bool
    threshold: int = Field(ge=1, le=100)
    webhook: bool
    silence: Literal["keep", "hour", "resume"] = "keep"


def alert_target(db, principal, suite_id, agent_id):
    get_or_404(db, EvaluationSuite, suite_id, "EvaluationSuite")
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce_agent_use(db, principal, agent=agent)
    return find_rule(db, suite_id, agent_id)


@router.get("/alerts/{suite_id}/{agent_id}")
def alert_history(
    suite_id: str, agent_id: str, principal: Principal = Depends(actor), db: Session = Depends(get_db)
):
    rule = alert_target(db, principal, suite_id, agent_id)
    events = (
        db.scalars(
            select(EvaluationAlert)
            .where(EvaluationAlert.rule_id == rule.id)
            .order_by(EvaluationAlert.created_at.desc())
            .limit(30)
        ).all()
        if rule
        else []
    )
    return {
        "editable": principal.role == "admin",
        "configured": bool(destination(principal.tenant_id)),
        "enabled": bool(rule and rule.enabled),
        "threshold": rule.threshold if rule else 100,
        "webhook": bool(rule and rule.webhook),
        "muted_until": rule.muted_until.replace(tzinfo=UTC) if rule and muted(rule) else None,
        "events": [
            {**e.payload, "delivery": e.delivery, "created_at": e.created_at.replace(tzinfo=UTC)} for e in events
        ],
    }


@router.put("/alerts/{suite_id}/{agent_id}")
def configure_alert(
    suite_id: str,
    agent_id: str,
    payload: AlertSettings,
    principal: Principal = Depends(actor),
    db: Session = Depends(get_db),
):
    if principal.role != "admin":
        raise HTTPException(403, "evaluation_admin_required")
    rule = alert_target(db, principal, suite_id, agent_id)
    if payload.enabled and payload.webhook and not destination(principal.tenant_id):
        raise HTTPException(409, "evaluation_webhook_missing")
    if not rule:
        rule = EvaluationRule(suite_id=suite_id, agent_id=agent_id)
        db.add(rule)
    rule.enabled = payload.enabled
    rule.threshold = payload.threshold
    rule.webhook = payload.webhook
    if payload.silence != "keep":
        rule.muted_until = now_utc() + timedelta(hours=1) if payload.silence == "hour" else None
    if rule.id and (not rule.enabled or not rule.webhook or muted(rule)):
        db.execute(
            update(EvaluationAlert)
            .where(
                EvaluationAlert.tenant_id == principal.tenant_id,
                EvaluationAlert.rule_id == rule.id,
                EvaluationAlert.delivery == "pending",
            )
            .values(delivery="muted")
        )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "evaluation_rule_conflict") from exc
    return alert_history(suite_id, agent_id, principal, db)


def view(job: EvaluationJob, principal: Principal):
    return {
        "id": job.id,
        "suite_id": job.suite_id,
        "agent_id": job.agent_id,
        "status": job.status,
        "threshold": job.threshold,
        "results": job.results,
        "schedule": job.schedule,
        "plan_id": job.plan_id,
        "created_at": job.created_at.replace(tzinfo=UTC),
        "next_at": job.next_at.replace(tzinfo=UTC) if job.next_at else None,
        "gate": job.status == "passed",
        "can_cancel": principal.user_id == job.user_id or principal.role == "admin",
    }


@router.post("/suites", status_code=201)
def publish(suite: SharedSuite, db: Session = Depends(get_db)):
    record = EvaluationSuite(content=suite.model_dump(exclude_none=True))
    db.add(record)
    db.commit()
    return {"id": record.id}


@router.get("/suites")
def suites(db: Session = Depends(get_db)):
    rows = db.scalars(select(EvaluationSuite).order_by(EvaluationSuite.created_at.desc()).limit(100))
    return [{"id": s.id, "name": s.content["name"], "count": len(s.content["cases"])} for s in rows]


@router.get("/suites/{suite_id}")
def suite_detail(suite_id: str, db: Session = Depends(get_db)):
    return get_or_404(db, EvaluationSuite, suite_id, "EvaluationSuite").content


@router.post("/jobs", status_code=202)
def enqueue(payload: QueueRequest, principal: Principal = Depends(actor), db: Session = Depends(get_db)):
    key = db.get(ApiKey, principal.key_id)
    if not key or not key.enabled or not principal.user_id or principal.user_id != key.user_id:
        raise HTTPException(403, "evaluation_key_required")
    get_or_404(db, EvaluationSuite, payload.suite_id, "EvaluationSuite")
    agent = get_or_404(db, Agent, payload.agent_id, "Agent")
    abac.enforce_agent_use(db, principal, agent=agent)
    due = None
    if payload.schedule:
        if not settings.cron_enabled:
            raise HTTPException(409, "cron_disabled")
        try:
            due = next_run_expression(payload.schedule, now_utc())
        except CronError as exc:
            raise HTTPException(422, "invalid_schedule") from exc
    job = EvaluationJob(
        **payload.model_dump(),
        key_id=key.id,
        user_id=principal.user_id,
        next_at=due,
        status="scheduled" if due else "queued",
    )
    db.add(job)
    db.commit()
    return view(job, principal)


@router.get("/jobs")
def jobs(principal: Principal = Depends(actor), db: Session = Depends(get_db)):
    recent = (
        select(EvaluationJob)
        .where(EvaluationJob.schedule.is_(None))
        .order_by(EvaluationJob.created_at.desc())
        .limit(30)
    )
    plans = select(EvaluationJob).where(EvaluationJob.status == "scheduled")
    return [view(job, principal) for job in [*db.scalars(plans), *db.scalars(recent)]]


@router.get("/jobs/{job_id}")
def job_detail(job_id: str, principal: Principal = Depends(actor), db: Session = Depends(get_db)):
    return view(get_or_404(db, EvaluationJob, job_id, "EvaluationJob"), principal)


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: str, principal: Principal = Depends(actor), db: Session = Depends(get_db)):
    job = get_or_404(db, EvaluationJob, job_id, "EvaluationJob")
    if principal.user_id != job.user_id and principal.role != "admin":
        raise HTTPException(403, "evaluation_owner_required")
    db.execute(
        update(EvaluationJob)
        .where(
            EvaluationJob.id == job.id,
            EvaluationJob.tenant_id == principal.tenant_id,
            EvaluationJob.status.in_(["scheduled", "queued", "running"]),
        )
        .values(status="cancelled", next_at=None)
    )
    db.commit()
    return view(job, principal)
