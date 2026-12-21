"""工作流执行、审批和表单接口。"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.v1.execution.workflow_common import WORKFLOW_ERRORS
from app.api.v1.execution.workflow_definitions import _definition
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.workflow import WorkflowCancellationRequest, WorkflowExecution, WorkflowOutboxEvent
from app.schemas.dto import Page, as_read
from app.schemas.workflow import (
    WorkflowApprovalCreate,
    WorkflowCancellationCreate,
    WorkflowCancellationRead,
    WorkflowExecutionDetailRead,
    WorkflowExecutionRead,
    WorkflowFormCreate,
    WorkflowOutboxEventRead,
    WorkflowRunCreate,
)
from app.services.audit.service import AuditService
from app.workflows import execution, graph
from app.workflows.backends import get_backend, start_safely

_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200

router = APIRouter(prefix="/api/v1", tags=["workflows"], dependencies=[Depends(get_principal)])


@router.post(
    "/workflow-definitions/{workflow_id}/runs",
    response_model=WorkflowExecutionRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=WORKFLOW_ERRORS,
    summary="按定义跑一次（202 + 轮询执行状态）",
)
def start_definition_run(
    workflow_id: str,
    payload: WorkflowRunCreate,
    background: BackgroundTasks,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = _definition(db, workflow_id)
    if not item.enabled:
        raise AppError(ErrorCode.CONFLICT, "该工作流已停用，不能发起运行", status_code=409)
    # 先校验后端配置（无副作用），配置写错时不留孤儿执行记录
    get_backend()

    execution_item = graph.start(db, item, payload_input=payload.input)
    AuditService(db).record(
        action="workflow.run_started",
        actor=principal_actor(principal),
        resource=f"workflow-definition:{item.id}",
        decision="allow",
        reason="按定义运行",
        detail={
            "execution_id": execution_item.id,
            "version": item.version,
            "input_keys": sorted(payload.input),
        },
    )
    db.commit()
    db.refresh(execution_item)

    background.add_task(start_safely, execution_item.id)
    return execution_item


def _detail(db: Session, item: WorkflowExecution) -> WorkflowExecutionDetailRead:
    payload = item.payload or {}
    spec = payload.get("spec") if isinstance(payload.get("spec"), dict) else {}
    raw_nodes = spec.get("nodes") if isinstance(spec, dict) else []
    node_policies = {
        str(node.get("id")): {
            "kind": node.get("kind"),
            "join": node.get("join", "all"),
            "on_error": node.get("on_error", spec.get("failure_policy", "fail_fast")),
            "cancellable": node.get(
                "cancellable",
                node.get("kind") in {"agent", "branch", "noop", "loop", "delay", "subflow"},
            ),
            "side_effect_risk": (
                "external_side_effect_may_continue"
                if node.get("kind") in {"tool", "http", "script"} and not node.get("cancellable", False)
                else None
            ),
        }
        for node in raw_nodes or []
        if isinstance(node, dict) and node.get("id")
    }
    return WorkflowExecutionDetailRead(
        id=item.id,
        kind=item.kind,
        status=item.status,
        step=item.step,
        workflow_id=item.workflow_id,
        current_node=item.current_node,
        output=item.output,
        error_code=item.error_code,
        error_message=item.error_message,
        attempts=item.attempts,
        created_at=item.created_at,
        started_at=item.started_at,
        finished_at=item.finished_at,
        node_outputs=item.node_outputs or None,
        approval=payload.get("approval"),
        form=payload.get("form"),
        delay=payload.get("delay"),
        subflow=payload.get("subflow"),
        input=payload.get("input"),
        node_state=payload.get("node_state"),
        node_policies=node_policies or None,
        interactions=list((payload.get("waits") or {}).values()) or None,
    )


@router.get(
    "/workflow-executions",
    response_model=Page[WorkflowExecutionRead],
    responses=WORKFLOW_ERRORS,
    summary="执行列表",
)
def list_executions(
    workflow_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = []
    if workflow_id:
        conditions.append(WorkflowExecution.workflow_id == workflow_id)
    if status_filter:
        conditions.append(WorkflowExecution.status == status_filter)
    total = count_rows(db, WorkflowExecution, *conditions)
    statement = select(WorkflowExecution)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(WorkflowExecution.created_at.desc(), WorkflowExecution.id).limit(limit).offset(offset)
    ).all()
    return Page[WorkflowExecutionRead](
        items=as_read(WorkflowExecutionRead, items), total=total, limit=limit, offset=offset
    )


@router.get(
    "/workflow-executions/{execution_id}",
    response_model=WorkflowExecutionDetailRead,
    responses=WORKFLOW_ERRORS,
    summary="执行详情（含每个节点产出与待审批信息）",
)
def get_execution_detail(
    execution_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _detail(db, get_or_404(db, WorkflowExecution, execution_id, "工作流执行"))


@router.post(
    "/workflow-executions/{execution_id}/resume",
    response_model=WorkflowExecutionDetailRead,
    responses=WORKFLOW_ERRORS,
    summary="续跑节点图执行",
)
def resume_definition_run(
    execution_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, WorkflowExecution, execution_id, "工作流执行")
    if item.kind != graph.KIND_WORKFLOW_RUN:
        raise AppError(ErrorCode.CONFLICT, "该执行不是节点图工作流", status_code=409)
    if item.status == execution.STATUS_FAILED:
        raise AppError(ErrorCode.CONFLICT, "执行已失败，不自动重试；请新建一次运行", status_code=409)
    if item.status == graph.STATUS_WAITING_APPROVAL:
        raise AppError(ErrorCode.CONFLICT, "该执行在等人工审批，请走 approve", status_code=409)

    graph.resume(execution_id)
    db.expire_all()
    result = get_or_404(db, WorkflowExecution, execution_id, "工作流执行")
    AuditService(db).record(
        action="workflow.resumed",
        actor=principal_actor(principal),
        resource=f"workflow:{execution_id}",
        decision="allow",
        reason="手动续跑",
        detail={"status": result.status, "step": result.step},
    )
    db.commit()
    return _detail(db, result)


@router.post(
    "/workflow-executions/{execution_id}/approve",
    response_model=WorkflowExecutionDetailRead,
    responses=WORKFLOW_ERRORS,
    summary="批准 / 拒绝挂起的审批节点",
)
def approve_execution_node(
    execution_id: str,
    payload: WorkflowApprovalCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, WorkflowExecution, execution_id, "工作流执行")
    if item.kind != graph.KIND_WORKFLOW_RUN:
        raise AppError(ErrorCode.CONFLICT, "该执行不是节点图工作流", status_code=409)

    result = graph.approve(
        execution_id,
        approved=payload.approved,
        actor=principal_actor(principal),
        reason=payload.reason,
        token=payload.token,
    )
    db.expire_all()
    item = get_or_404(db, WorkflowExecution, execution_id, "工作流执行")
    AuditService(db).record(
        action="workflow.approved" if payload.approved else "workflow.rejected",
        actor=principal_actor(principal),
        resource=f"workflow:{execution_id}",
        decision="allow" if payload.approved else "deny",
        reason=payload.reason or ("批准" if payload.approved else "拒绝"),
        detail={"status": result["status"], "node": result.get("node")},
    )
    db.commit()
    return _detail(db, item)


@router.post(
    "/workflow-executions/{execution_id}/form",
    response_model=WorkflowExecutionDetailRead,
    responses=WORKFLOW_ERRORS,
    summary="提交 form 节点的表单并续跑",
)
def submit_execution_form(
    execution_id: str,
    payload: WorkflowFormCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, WorkflowExecution, execution_id, "工作流执行")
    if item.kind != graph.KIND_WORKFLOW_RUN:
        raise AppError(ErrorCode.CONFLICT, "该执行不是节点图工作流", status_code=409)
    result = graph.submit_form(
        execution_id,
        payload.values,
        actor=principal_actor(principal),
        token=payload.token,
    )
    db.expire_all()
    item = get_or_404(db, WorkflowExecution, execution_id, "工作流执行")
    AuditService(db).record(
        action="workflow.form_submitted",
        actor=principal_actor(principal),
        resource=f"workflow:{execution_id}",
        decision="allow",
        reason="提交工作流表单",
        detail={"status": result["status"], "fields": sorted(payload.values)},
    )
    db.commit()
    db.refresh(item)
    return _detail(db, item)


@router.post(
    "/workflow-executions/{execution_id}/nodes/{node_id}/replay",
    response_model=WorkflowExecutionDetailRead,
    responses=WORKFLOW_ERRORS,
    summary="Replay one failed workflow node",
)
def replay_execution_node(
    execution_id: str,
    node_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, WorkflowExecution, execution_id, "workflow execution")
    if item.kind != graph.KIND_WORKFLOW_RUN:
        raise AppError(ErrorCode.CONFLICT, "execution is not a graph workflow", status_code=409)
    result = graph.replay_failed_node(execution_id, node_id)
    db.expire_all()
    item = get_or_404(db, WorkflowExecution, execution_id, "workflow execution")
    AuditService(db).record(
        action="workflow.node_replayed",
        actor=principal_actor(principal),
        resource=f"workflow:{execution_id}:node:{node_id}",
        decision="allow",
        reason="manual dead-letter replay",
        detail={"status": result["status"]},
    )
    db.commit()
    return _detail(db, item)


@router.post(
    "/workflow-executions/{execution_id}/nodes/{node_id}/cancel",
    response_model=WorkflowCancellationRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=WORKFLOW_ERRORS,
    summary="Request idempotent cancellation of a workflow node",
)
def cancel_execution_node(
    execution_id: str,
    node_id: str,
    payload: WorkflowCancellationCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, WorkflowExecution, execution_id, "workflow execution")
    if item.kind != graph.KIND_WORKFLOW_RUN:
        raise AppError(ErrorCode.CONFLICT, "execution is not a graph workflow", status_code=409)
    request = graph.request_node_cancellation(
        execution_id,
        node_id,
        idempotency_key=payload.idempotency_key,
        reason=payload.reason,
        timeout_seconds=payload.timeout_seconds,
    )
    AuditService(db).record(
        action="workflow.node_cancel_requested",
        actor=principal_actor(principal),
        resource=f"workflow:{execution_id}:node:{node_id}",
        decision="allow",
        reason=payload.reason or "manual cancellation",
        detail={"request_id": request.id, "idempotency_key": request.idempotency_key},
    )
    db.commit()
    return WorkflowCancellationRead.model_validate(request)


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
