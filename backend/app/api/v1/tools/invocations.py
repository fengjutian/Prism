"""工具调用记录：索引查询与某次调用的产物清单。

可见性按 ABAC 规则与分级计算：平台管理员与命中绕过规则的账号看到全部，
其余账号只能看到自己有权访问的 Agent / 会话下的调用记录。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from app.api.contracts import CONFLICT_ERRORS
from app.api.deps import require_permission
from app.api.helpers import count_rows
from app.api.pagination import PageParams
from app.api.v1.tools.artifacts import _artifact_page
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, ToolArtifact, ToolInvocation
from app.schemas.dto import Page, ToolArtifactRead, ToolInvocationRead, as_read
from app.services.governance import abac

router = APIRouter()


def _invocation_visibility(db: Session, principal: Principal):
    if (
        not settings.abac_enabled
        or principal.platform_admin
        or (principal.role == "admin" and settings.abac_admin_bypass)
    ):
        return ()

    rules = abac.load_rules(db, resource_type="agent", action="read")
    conversation_filter = abac.conversation_read_filter(db, principal, Conversation.id)
    if not rules and not conversation_filter:
        return ()

    conditions: list[ColumnElement[bool]] = []
    if rules:
        visible_agent_ids = [
            agent.id
            for agent in db.scalars(select(Agent))
            if abac.decide(
                db, principal, action="read", resource_type="agent", resource=agent, rules=rules
            ).allowed
        ]
        conditions.append(ToolInvocation.agent_id.in_(visible_agent_ids))
    visible_conversation = select(Conversation.id).where(
        Conversation.id == ToolInvocation.conversation_id,
        Conversation.tenant_id == ToolInvocation.tenant_id,
        Conversation.agent_id == ToolInvocation.agent_id,
        *conversation_filter,
    )
    conditions.append(or_(ToolInvocation.conversation_id.is_(None), visible_conversation.exists()))
    return conditions


@router.get("/tool-invocations", response_model=Page[ToolInvocationRead])
def list_tool_invocations(
    run_id: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conditions = list(_invocation_visibility(db, _principal))
    if run_id:
        conditions.append(ToolInvocation.run_id == run_id)
    if tool_name:
        conditions.append(ToolInvocation.tool_name == tool_name)

    total = count_rows(db, ToolInvocation, *conditions)
    statement = select(ToolInvocation)
    if conditions:
        statement = statement.where(*conditions)
    items = db.scalars(
        statement.order_by(ToolInvocation.started_at.desc(), ToolInvocation.id)
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return Page[ToolInvocationRead](
        items=as_read(ToolInvocationRead, items), total=total, limit=page.limit, offset=page.offset
    )


@router.get(
    "/tool-invocations/{invocation_id}/artifacts",
    response_model=Page[ToolArtifactRead],
    responses=CONFLICT_ERRORS,
)
def list_tool_artifacts(
    invocation_id: str,
    page: PageParams = Depends(),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """列出一次调用的产物索引（不返回文件内容）。"""
    invocation = db.scalar(
        select(ToolInvocation.id).where(
            ToolInvocation.id == invocation_id,
            *_invocation_visibility(db, _principal),
        )
    )
    if invocation is None:
        raise AppError(ErrorCode.NOT_FOUND, "ToolInvocation not found", status_code=404)

    conditions = [ToolArtifact.invocation_id == invocation_id]
    return _artifact_page(db, _principal, page, conditions, (ToolArtifact.path, ToolArtifact.id))
