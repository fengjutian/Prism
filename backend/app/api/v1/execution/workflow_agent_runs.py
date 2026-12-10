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

from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.execution.workflow_common import WORKFLOW_ERRORS
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Conversation
from app.models.workflow import WorkflowExecution
from app.schemas.workflow import (
    WorkflowAgentRunCreate,
    WorkflowExecutionRead,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.workflows import execution
from app.workflows.backends import get_backend, start_safely

_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200

router = APIRouter(prefix="/api/v1", tags=["workflows"], dependencies=[Depends(get_principal)])


@router.post(
    "/workflows/agent-runs",
    response_model=WorkflowExecutionRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=WORKFLOW_ERRORS,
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
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
    # 先校验后端配置（无副作用），再落执行记录：配置写错时不留孤儿记录。
    get_backend()
    item = execution.create_execution(db, conversation_id=conversation.id, content=payload.content)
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
    responses=WORKFLOW_ERRORS,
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
    responses=WORKFLOW_ERRORS,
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
