"""工作流定义接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import count_rows, get_or_404
from app.api.v1.execution.workflow_common import WORKFLOW_ERRORS
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.base import now_utc
from app.models.workflow import Workflow
from app.schemas.dto import Page, as_read
from app.schemas.workflow import (
    WorkflowDefinitionCreate,
    WorkflowDefinitionRead,
    WorkflowDefinitionUpdate,
    WorkflowDiagramRead,
    WorkflowSpecValidateRead,
    WorkflowSpecValidateRequest,
)
from app.services.audit.service import AuditService
import prism_workflow_dsl as dsl

from app.workflows.templates import TEMPLATES

_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200

router = APIRouter(prefix="/api/v1", tags=["workflows"], dependencies=[Depends(get_principal)])


def _definition(db: Session, workflow_id: str) -> Workflow:
    return get_or_404(db, Workflow, workflow_id, "工作流定义")


@router.post(
    "/workflow-definitions",
    response_model=WorkflowDefinitionRead,
    status_code=status.HTTP_201_CREATED,
    responses=WORKFLOW_ERRORS,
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


@router.get("/workflow-templates")
def list_workflow_templates(_principal: Principal = Depends(require_permission(READ))):
    """内置工作流模板；spec 的 agent 字段可用运行输入（如 {{input.researcher_agent}}）解析。"""
    return {
        "items": [
            {
                "id": item["id"],
                "name": item["name"],
                "description": item["description"],
                "parameters": item["parameters"],
                "sample_input": item.get("sample_input", dict.fromkeys(item["parameters"], "")),
                "spec": item["spec"],
            }
            for item in TEMPLATES
        ]
    }


@router.post(
    "/workflow-templates/{template_id}/definitions",
    response_model=WorkflowDefinitionRead,
    status_code=status.HTTP_201_CREATED,
    responses=WORKFLOW_ERRORS,
    summary="从内置模板创建工作流定义",
)
def create_definition_from_template(
    template_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    template = next((item for item in TEMPLATES if item["id"] == template_id), None)
    if template is None:
        raise AppError(ErrorCode.NOT_FOUND, "Workflow template not found", status_code=404)
    spec = dsl.load(template["spec"])
    item = Workflow(
        name=template["name"],
        description=template["description"],
        spec=spec.to_dict(),
        version=1,
        enabled=True,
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
        reason="从模板新建定义",
        detail={"name": item.name, "nodes": len(spec.nodes), "template": template_id},
    )
    db.commit()
    db.refresh(item)
    return item


@router.get(
    "/workflow-definitions",
    response_model=Page[WorkflowDefinitionRead],
    responses=WORKFLOW_ERRORS,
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
    return Page[WorkflowDefinitionRead](
        items=as_read(WorkflowDefinitionRead, items), total=total, limit=limit, offset=offset
    )


@router.get(
    "/workflow-definitions/{workflow_id}",
    response_model=WorkflowDefinitionRead,
    responses=WORKFLOW_ERRORS,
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
    responses=WORKFLOW_ERRORS,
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
    responses=WORKFLOW_ERRORS,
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
    responses=WORKFLOW_ERRORS,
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
    responses=WORKFLOW_ERRORS,
    summary="渲染 mermaid 流程图（只读）",
)
def definition_diagram(
    workflow_id: str,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = _definition(db, workflow_id)
    return WorkflowDiagramRead(mermaid=dsl.to_mermaid(dsl.load(item.spec)))
