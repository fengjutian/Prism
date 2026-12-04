"""持久化工作流接口。

工作流不是新的执行引擎：它只是把「运行一次 Agent」拆成可续跑的步骤，
并暴露查询/续跑入口。设计与边界见 docs/features/workflows/durable-workflows.md。

节点图（V1.0）在同一组路由上扩出来，但**路径刻意分开**：

- `/workflow-definitions`：定义（声明）；
- `/workflow-executions`：执行（实例）；
- `/workflows/...`：V0.4 的线性执行，保留给已有调用方，不改语义。

分开的原因不是洁癖：`/workflows/{id}` 已经被执行 id 占用，再塞定义进去，
一个路径参数就要靠注册顺序决定命中哪张表——这种隐式约定迟早出事。
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Conversation, Workflow, WorkflowExecution, now_utc
from app.schemas.dto import (
    ErrorEnvelope,
    Page,
    WorkflowAgentRunCreate,
    WorkflowApprovalCreate,
    WorkflowDefinitionCreate,
    WorkflowDefinitionRead,
    WorkflowDefinitionUpdate,
    WorkflowDiagramRead,
    WorkflowExecutionDetailRead,
    WorkflowExecutionRead,
    WorkflowFormCreate,
    WorkflowRunCreate,
    WorkflowSpecValidateRead,
    WorkflowSpecValidateRequest,
)
from app.services.audit.service import AuditService
from app.workflows import dsl, execution, graph
from app.workflows.backends import get_backend, start_safely

_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "状态冲突"},
    422: {"model": ErrorEnvelope, "description": "工作流定义不合法"},
    503: {"model": ErrorEnvelope, "description": "工作流后端不可用"},
}


router = APIRouter(prefix="/api/v1", tags=["workflows"], dependencies=[Depends(get_principal)])


@router.post(
    "/workflows/agent-runs",
    response_model=WorkflowExecutionRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
    summary="以持久化工作流执行一次 Agent 运行",
)
async def start_agent_run(
    payload: WorkflowAgentRunCreate,
    background: BackgroundTasks,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """创建执行记录并异步启动。

    返回 202 而不是等结果：工作流的意义就是「不把请求生命周期绑在执行上」。
    客户端用 `GET /workflows/{id}` 轮询状态。
    """
    conversation = get_or_404(db, Conversation, payload.conversation_id, "Conversation")
    # 先校验后端配置（无副作用），再落执行记录：配置写错时不留孤儿记录。
    get_backend()
    item = execution.create_execution(
        db, conversation_id=conversation.id, content=payload.content
    )
    AuditService(db).record(
        action="workflow.started",
        actor=principal_actor(principal),
        resource=f"workflow:{item.id}",
        decision="allow",
        reason="agent_run",
        detail={"conversation_id": conversation.id},
    )
    db.commit()
    db.refresh(item)

    # 用 start_safely 而不是 backend.start：后台失败没人接，必须写回 DB。
    background.add_task(start_safely, item.id)
    return item


@router.get(
    "/workflows/{execution_id}",
    response_model=WorkflowExecutionRead,
    responses=_ERRORS,
    summary="查询工作流执行状态",
)
def get_execution(
    execution_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return get_or_404(db, WorkflowExecution, execution_id, "工作流执行")


@router.post(
    "/workflows/{execution_id}/resume",
    response_model=WorkflowExecutionRead,
    responses=_ERRORS,
    summary="续跑一个未结束的工作流",
)
def resume_execution(
    execution_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """续跑「pending / running」的执行。

    **失败的执行不自动重试**：`workflow_interrupted` 意味着上一次运行可能已经
    产生了副作用（消息、token、工具调用），重跑要由人决定。
    """
    item = get_or_404(db, WorkflowExecution, execution_id, "工作流执行")
    if item.status == execution.STATUS_FAILED:
        raise AppError(
            ErrorCode.CONFLICT,
            "执行已失败，不自动重试；请新建一次运行",
            status_code=409,
        )
    if item.status == execution.STATUS_SUCCEEDED:
        return item

    execution.resume(execution_id)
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
    db.refresh(result)
    return result


# ---------------------------------------------------------------------------
# 节点图：定义
# ---------------------------------------------------------------------------


def _definition(db: Session, workflow_id: str) -> Workflow:
    return get_or_404(db, Workflow, workflow_id, "工作流定义")


@router.post(
    "/workflow-definitions",
    response_model=WorkflowDefinitionRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
    summary="创建工作流定义（DSL 在这里校验）",
)
def create_definition(
    payload: WorkflowDefinitionCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    spec = dsl.load(payload.spec)
    item = Workflow(
        name=payload.name,
        description=payload.description,
        # 存归一化后的 DSL：糖（next / then / else）已经展开成边表，
        # 执行器与渲染器读同一份形状。
        spec=spec.to_dict(),
        version=1,
        enabled=payload.enabled,
        created_at=now_utc(),
        updated_at=now_utc(),
    )
    db.add(item)
    db.flush()
    AuditService(db).record(
        action="workflow.definition_created",
        actor=principal_actor(principal),
        resource=f"workflow-definition:{item.id}",
        decision="allow",
        reason="新建定义",
        detail={"name": item.name, "nodes": len(spec.nodes)},
    )
    db.commit()
    db.refresh(item)
    return item


@router.get(
    "/workflow-definitions",
    response_model=Page[WorkflowDefinitionRead],
    responses=_ERRORS,
    summary="工作流定义列表",
)
def list_definitions(
    enabled: bool | None = Query(default=None),
    limit: int = Query(_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = [] if enabled is None else [Workflow.enabled.is_(enabled)]
    total = count_rows(db, Workflow, *conditions)
    statement = select(Workflow)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(Workflow.updated_at.desc(), Workflow.id).limit(limit).offset(offset)
    ).all()
    return Page[WorkflowDefinitionRead](items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/workflow-definitions/{workflow_id}",
    response_model=WorkflowDefinitionRead,
    responses=_ERRORS,
    summary="工作流定义详情",
)
def get_definition(
    workflow_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _definition(db, workflow_id)


@router.patch(
    "/workflow-definitions/{workflow_id}",
    response_model=WorkflowDefinitionRead,
    responses=_ERRORS,
    summary="修改工作流定义（改 spec 会把 version +1）",
)
def update_definition(
    workflow_id: str,
    payload: WorkflowDefinitionUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = _definition(db, workflow_id)
    changed: list[str] = []
    if payload.name is not None:
        item.name = payload.name
        changed.append("name")
    if payload.description is not None:
        item.description = payload.description
        changed.append("description")
    if payload.enabled is not None:
        item.enabled = payload.enabled
        changed.append("enabled")
    if payload.spec is not None:
        # 先校验再落库：坏定义进了库，下次执行才炸，排查成本高一个数量级
        item.spec = dsl.load(payload.spec).to_dict()
        item.version = (item.version or 1) + 1
        changed.append("spec")
    item.updated_at = now_utc()
    AuditService(db).record(
        action="workflow.definition_updated",
        actor=principal_actor(principal),
        resource=f"workflow-definition:{item.id}",
        decision="allow",
        reason="修改定义",
        detail={"fields": changed, "version": item.version},
    )
    db.commit()
    db.refresh(item)
    return item


@router.delete(
    "/workflow-definitions/{workflow_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
    summary="删除工作流定义（在跑的实例不受影响）",
)
def delete_definition(
    workflow_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = _definition(db, workflow_id)
    AuditService(db).record(
        action="workflow.definition_deleted",
        actor=principal_actor(principal),
        resource=f"workflow-definition:{item.id}",
        decision="allow",
        reason="删除定义",
        detail={"name": item.name},
    )
    db.delete(item)
    db.commit()


@router.post(
    "/workflow-specs/validate",
    response_model=WorkflowSpecValidateRead,
    responses=_ERRORS,
    summary="只校验 DSL，不落库",
)
def validate_spec(
    payload: WorkflowSpecValidateRequest,
    _principal: Principal = Depends(require_permission(READ)),
):
    spec = dsl.load(payload.spec)
    return WorkflowSpecValidateRead(
        valid=True,
        node_count=len(spec.nodes),
        edge_count=len(spec.edges),
        mermaid=dsl.to_mermaid(spec),
    )


@router.get(
    "/workflow-definitions/{workflow_id}/diagram",
    response_model=WorkflowDiagramRead,
    responses=_ERRORS,
    summary="渲染 mermaid 流程图（只读）",
)
def definition_diagram(
    workflow_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = _definition(db, workflow_id)
    return WorkflowDiagramRead(mermaid=dsl.to_mermaid(dsl.load(item.spec)))


# ---------------------------------------------------------------------------
# 节点图：执行
# ---------------------------------------------------------------------------


@router.post(
    "/workflow-definitions/{workflow_id}/runs",
    response_model=WorkflowExecutionRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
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
    )


@router.get(
    "/workflow-executions",
    response_model=Page[WorkflowExecutionRead],
    responses=_ERRORS,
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
        statement.order_by(WorkflowExecution.created_at.desc(), WorkflowExecution.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[WorkflowExecutionRead](items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/workflow-executions/{execution_id}",
    response_model=WorkflowExecutionDetailRead,
    responses=_ERRORS,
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
    responses=_ERRORS,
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
    responses=_ERRORS,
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
    responses=_ERRORS,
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
