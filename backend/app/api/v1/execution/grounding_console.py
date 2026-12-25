"""Human triage and version-specific evaluation history."""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_POLICY, Principal
from app.db.session import get_db
from app.models.entities import Agent, AgentVersion, Run
from app.models.grounding_records import GroundingIncident, QualityReport
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.grounding.quality import quality_metrics

# 这些端点原先挂在 run 模块的 router 下面（那个 router 带 /api/v1 前缀、
# runs 标签与 get_principal 依赖）。拆到 app/api/router.py 直接注册后，
# 父级的那三样不会自动继承，必须在这里自己声明，否则路径会变成裸
# /grounding/*、标签消失、鉴权依赖也没了。
router = APIRouter(prefix="/api/v1/grounding", tags=["runs"], dependencies=[Depends(get_principal)])


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Literal["reviewing", "resolved", "dismissed", "open"]
    revision: int = Field(ge=1)
    note: str = Field(min_length=1, max_length=1000)


def visible(db, principal):
    filters = abac.conversation_read_filter(db, principal, Run.conversation_id)
    runs = select(Run.id)
    if filters:
        runs = runs.where(or_(Run.conversation_id.is_(None), *filters))
    return GroundingIncident.run_id.in_(runs)


@router.get("/incidents")
def incidents(
    status: Literal["open", "reviewing", "resolved", "dismissed"] = "open",
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
) -> list[dict]:
    items = db.scalars(
        select(GroundingIncident)
        .where(visible(db, principal), GroundingIncident.status == status)
        .order_by(GroundingIncident.created_at.desc(), GroundingIncident.run_id)
        .limit(50)
        .offset(offset)
    )
    return [
        {
            "run_id": i.run_id,
            "outcome": i.outcome,
            "status": i.status,
            "owner": i.owner,
            "note": i.note,
            "revision": i.revision,
            "created_at": i.created_at,
        }
        for i in items
    ]


@router.post("/incidents/{run_id}")
def decide_incident(
    run_id: str,
    payload: Decision,
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
) -> dict:
    actor = principal_actor(principal)
    row = db.scalar(select(GroundingIncident).where(visible(db, principal), GroundingIncident.run_id == run_id))
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "Incident unavailable", status_code=404)
    before = row.status
    transitions = {
        "open": {"reviewing"},
        "reviewing": {"resolved", "dismissed", "open"},
        "resolved": {"open"},
        "dismissed": {"open"},
    }
    if payload.status not in transitions[before] or (
        before == "reviewing" and row.owner != actor and payload.status != "open"
    ):
        raise AppError(ErrorCode.CONFLICT, "Claim the incident before closing it", status_code=409)
    result = db.execute(
        update(GroundingIncident)
        .where(
            GroundingIncident.run_id == run_id,
            GroundingIncident.tenant_id == principal.tenant_id,
            GroundingIncident.revision == payload.revision,
            GroundingIncident.status == before,
        )
        .values(
            status=payload.status,
            owner=actor if payload.status != "open" else "",
            note=payload.note,
            revision=payload.revision + 1,
        )
        .execution_options(synchronize_session=False)
    )
    if getattr(result, "rowcount", None) != 1:
        raise AppError(ErrorCode.CONFLICT, "Reload the incident", status_code=409)
    AuditService(db).record(
        action="grounding.incident.transition",
        actor=actor,
        resource=f"run:{run_id}",
        decision="allow",
        reason="Manual verification review",
        detail={"from": before, "to": payload.status, "revision": payload.revision + 1},
    )
    db.commit()
    return {"status": payload.status, "revision": payload.revision + 1}


def authorize(db, principal, agent_id, action):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action=action, resource_type="agent", resource=agent)


@router.post("/quality/{agent_id}/{version_id}")
def register_report(
    agent_id: str,
    version_id: str,
    counts: dict[str, StrictInt],
    principal: Principal = Depends(require_permission(WRITE_POLICY)),
    db: Session = Depends(get_db),
) -> dict:
    authorize(db, principal, agent_id, "write")
    version = get_or_404(db, AgentVersion, version_id, "Agent version")
    if version.agent_id != agent_id:
        raise AppError(ErrorCode.NOT_FOUND, "Unknown version", status_code=404)
    try:
        metrics, failed = quality_metrics(counts)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    report = QualityReport(agent_id=agent_id, version_id=version_id, counts=counts)
    db.add(report)
    db.flush()
    AuditService(db).record(
        action="grounding.quality.record",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="Quality report",
        detail={"version_id": version_id, "report_id": report.id, "failed": failed},
    )
    db.commit()
    return {"metrics": metrics, "failed": failed}


@router.get("/quality/{agent_id}")
def quality_history(
    agent_id: str,
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> list[dict]:
    authorize(db, principal, agent_id, "read")
    reports = db.scalars(
        select(QualityReport)
        .where(QualityReport.agent_id == agent_id)
        .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
        .offset(offset)
        .limit(50)
    )
    items = []
    for report in reports:
        metrics, failed = quality_metrics(report.counts)
        items.append(
            {
                "version_id": report.version_id,
                "date": report.created_at,
                "metrics": metrics,
                "failed": failed,
                "counts": report.counts,
            }
        )
    return items
