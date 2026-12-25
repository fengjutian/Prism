"""工作流取消记录与 outbox（死信）事件接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.v1.execution.workflow_common import WORKFLOW_ERRORS
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.workflow import WorkflowCancellationRequest, WorkflowOutboxEvent
from app.schemas.dto import Page, as_read
from app.schemas.workflow import WorkflowCancellationRead, WorkflowOutboxEventRead
from app.services.audit.service import AuditService
from app.workflows import graph

_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200

router = APIRouter(prefix="/api/v1", tags=["workflows"], dependencies=[Depends(get_principal)])


@router.get(
    "/workflow-cancellations",
    response_model=Page[WorkflowCancellationRead],
    responses=WORKFLOW_ERRORS,
    summary="List cancellation requests, including lookup by external job id",
)
def list_workflow_cancellations(
    execution_id: str | None = Query(default=None),
    external_job_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = []
    if execution_id:
        conditions.append(WorkflowCancellationRequest.execution_id == execution_id)
    if external_job_id:
        conditions.append(WorkflowCancellationRequest.external_job_id == external_job_id)
    if status_filter:
        conditions.append(WorkflowCancellationRequest.status == status_filter)
    total = count_rows(db, WorkflowCancellationRequest, *conditions)
    statement = select(WorkflowCancellationRequest)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(
            WorkflowCancellationRequest.requested_at.desc(),
            WorkflowCancellationRequest.id,
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[WorkflowCancellationRead](
        items=as_read(WorkflowCancellationRead, items),
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/workflow-cancellations/{request_id}",
    response_model=WorkflowCancellationRead,
    responses=WORKFLOW_ERRORS,
    summary="Get final cancellation state and external job id",
)
def get_workflow_cancellation(
    request_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return get_or_404(db, WorkflowCancellationRequest, request_id, "workflow cancellation")


@router.get(
    "/workflow-outbox-events",
    response_model=Page[WorkflowOutboxEventRead],
    responses=WORKFLOW_ERRORS,
    summary="List and filter workflow outbox or dead-letter events",
)
def list_workflow_outbox_events(
    status_filter: str | None = Query(default=None, alias="status"),
    execution_id: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    limit: int = Query(_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = []
    if status_filter:
        conditions.append(WorkflowOutboxEvent.status == status_filter)
    if execution_id:
        conditions.append(WorkflowOutboxEvent.execution_id == execution_id)
    if event_type:
        conditions.append(WorkflowOutboxEvent.event_type == event_type)
    total = count_rows(db, WorkflowOutboxEvent, *conditions)
    statement = select(WorkflowOutboxEvent)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(WorkflowOutboxEvent.created_at.desc(), WorkflowOutboxEvent.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[WorkflowOutboxEventRead](
        items=as_read(WorkflowOutboxEventRead, items),
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/workflow-outbox-events/{event_id}/replay",
    response_model=WorkflowOutboxEventRead,
    responses=WORKFLOW_ERRORS,
    summary="Replay one workflow dead-letter event",
)
def replay_workflow_outbox_event(
    event_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    event = graph.replay_outbox_event(event_id)
    AuditService(db).record(
        action="workflow.outbox_replayed",
        actor=principal_actor(principal),
        resource=f"workflow-outbox:{event_id}",
        decision="allow",
        reason="manual dead-letter replay",
        detail={"execution_id": event.execution_id, "event_type": event.event_type},
    )
    db.commit()
    return WorkflowOutboxEventRead.model_validate(event)
