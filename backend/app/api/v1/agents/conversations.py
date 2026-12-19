"""Agent 下的会话集合：新建与列表。

会话本体（读 / 改 / 删 / 消息）在 `v1/conversations/`；这里只处理
「从 Agent 视角看会话」这两个端点。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.contracts import NOT_FOUND_ERRORS
from app.api.deps import require_permission
from app.api.helpers import get_or_404
from app.api.pagination import PageParams
from app.core.config import settings
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation
from app.schemas.dto import ConversationCreate, ConversationRead, Page, as_read
from app.services.conversations.conversation_modes import normalize_mode
from app.services.conversations.conversation_settings import (
    normalize_conversation_model,
    normalize_knowledge_base_ids,
    normalize_knowledge_filters,
)
from app.services.governance import abac
from app.services.governance.task_budget import ensure_task_budget

router = APIRouter()


@router.post(
    "/agents/{agent_id}/conversations",
    response_model=ConversationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_conversation(
    agent_id: str,
    payload: ConversationCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    # 共享的 `use` 授权允许在这里开会话，但不允许改 Agent 配置。
    abac.enforce_agent_use(db, principal, agent=agent)
    item = Conversation(
        agent_id=agent_id,
        title=payload.title,
        mode=normalize_mode(payload.mode, default=settings.default_conversation_mode),
        model=normalize_conversation_model(payload.model),
        knowledge_base_ids=normalize_knowledge_base_ids(db, payload.knowledge_base_ids),
        knowledge_filters=normalize_knowledge_filters(payload.knowledge_filters),
    )
    db.add(item)
    db.flush()
    ensure_task_budget(db, item.id, payload.task_template_id)
    db.commit()
    db.refresh(item)
    return item


@router.get(
    "/agents/{agent_id}/conversations",
    response_model=Page[ConversationRead],
    responses=NOT_FOUND_ERRORS,
)
def list_conversations(
    agent_id: str,
    page: PageParams = Depends(),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    conditions = (
        Conversation.agent_id == agent_id,
        *abac.conversation_read_filter(db, principal, Conversation.id),
    )
    total = db.scalar(select(func.count()).select_from(Conversation).where(*conditions)) or 0
    items = db.scalars(
        select(Conversation)
        .where(*conditions)
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    return Page[ConversationRead](
        items=as_read(ConversationRead, items), total=total, limit=page.limit, offset=page.offset
    )
