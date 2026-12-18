"""会话本体：读 / 改 / 删 / 消息历史。

授权跟着 **Agent** 走，不跟着会话走：会话是 Agent 的下级资源，
`abac.enforce` 判的是 Agent 的可见性与可写性。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.contracts import NOT_FOUND_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.pagination import PageParams
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, Message, MessageAttachment
from app.schemas.dto import (
    ConversationRead,
    ConversationUpdate,
    ErrorEnvelope,
    MessageAttachmentRead,
    MessageRead,
    Page,
)
from app.services.artifacts.deletion import delete_conversation_artifacts
from app.services.audit.service import AuditService
from app.services.conversations import attachment_originals
from app.services.conversations.conversation_modes import normalize_mode
from app.services.conversations.conversation_settings import (
    normalize_conversation_model,
    normalize_knowledge_base_ids,
    normalize_knowledge_filters,
)
from app.services.conversations.word_export import export_reply_as_word, word_delivery_link
from app.services.governance import abac

router = APIRouter()


@router.get("/conversations/{conversation_id}", response_model=ConversationRead, responses=NOT_FOUND_ERRORS)
def get_conversation(
    conversation_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=item)
    agent = db.get(Agent, item.agent_id)
    if agent is not None:
        abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    return item


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationRead,
    responses={**NOT_FOUND_ERRORS, 422: {"model": ErrorEnvelope}},
)
def update_conversation(
    conversation_id: str,
    payload: ConversationUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=item)
    agent = db.get(Agent, item.agent_id)
    if agent is not None:
        # 重命名/改模型属于「使用会话」，不是「改 Agent 配置」：
        # 被共享 `use` 的人也应该能整理自己开的会话。
        abac.enforce_agent_use(db, principal, agent=agent)
    if payload.title is not None:
        item.title = payload.title
    if payload.mode is not None:
        item.mode = normalize_mode(payload.mode)
    if payload.model is not None:
        item.model = normalize_conversation_model(payload.model)
    if payload.knowledge_base_ids is not None:
        item.knowledge_base_ids = normalize_knowledge_base_ids(db, payload.knowledge_base_ids)
    if payload.knowledge_filters is not None:
        item.knowledge_filters = normalize_knowledge_filters(payload.knowledge_filters)
    db.commit()
    db.refresh(item)
    return item


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=NOT_FOUND_ERRORS,
)
def delete_conversation(
    conversation_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    item = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=item)
    agent = db.get(Agent, item.agent_id)
    if agent is not None:
        abac.enforce_agent_use(db, principal, agent=agent)
    AuditService(db).record(
        action="conversation.delete",
        actor=principal_actor(principal),
        resource=f"conversation:{conversation_id}",
        decision="allow",
        reason="删除会话",
        detail={"title": item.title, "agent_id": item.agent_id},
    )
    delete_conversation_artifacts(db, [conversation_id])
    attachment_originals.delete_for_conversation(db, conversation_id)
    db.delete(item)
    db.commit()


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}",
    status_code=204,
    responses=NOT_FOUND_ERRORS,
)
def delete_assistant_message(
    conversation_id: str,
    message_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="write", resource_type="conversation", resource=conversation)
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
    agent = get_or_404(db, Agent, conversation.agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    message = get_or_404(db, Message, message_id, "Message")
    if message.conversation_id != conversation.id or message.role != "assistant":
        raise AppError(ErrorCode.NOT_FOUND, "Message not found", status_code=404)
    db.delete(message)
    conversation.summary = None
    conversation.summary_message_count = 0
    AuditService(db).record(
        action="conversation.message.delete",
        actor=principal_actor(principal),
        resource=f"conversation:{conversation_id}",
        decision="allow",
        reason="删除助手回复",
        detail={"message_id": message_id},
    )
    db.commit()


@router.get(
    "/conversations/{conversation_id}/messages/{message_id}/word",
    response_class=Response,
    responses=NOT_FOUND_ERRORS,
)
def download_message_word(
    conversation_id: str,
    message_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
) -> Response:
    conversation = get_conversation(conversation_id, principal, db)
    message = get_or_404(db, Message, message_id, "Message")
    if message.conversation_id != conversation.id or message.role != "assistant" or not message.content.strip():
        raise AppError(ErrorCode.NOT_FOUND, "Message not found", status_code=404)
    return Response(
        export_reply_as_word(message.content.removesuffix(word_delivery_link(conversation.id, message.id))),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": "attachment; filename=reply.docx", "Cache-Control": "no-store"},
    )


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=Page[MessageRead],
    responses=NOT_FOUND_ERRORS,
)
def list_messages(
    conversation_id: str,
    page: PageParams = Depends(),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
    agent = db.get(Agent, conversation.agent_id)
    if agent is not None:
        abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    total = (
        db.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == conversation_id)) or 0
    )
    items = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc(), Message.id)
        .limit(page.limit)
        .offset(page.offset)
    ).all()
    by_message: dict[str, list[MessageAttachmentRead]] = {}
    if items:
        attachments = db.scalars(
            select(MessageAttachment).where(
                MessageAttachment.message_id.in_([item.id for item in items])
            )
        ).all()
        for attachment in attachments:
            if attachment.message_id is None:
                continue
            by_message.setdefault(attachment.message_id, []).append(
                MessageAttachmentRead(
                    id=attachment.id,
                    filename=attachment.filename,
                    bytes=attachment.bytes,
                    chars=attachment.chars,
                    content_type=attachment.content_type,
                    has_original=bool(attachment.original_key),
                )
            )
    reads = [
        MessageRead.model_validate(item).model_copy(
            update={"attachments": by_message.get(item.id, [])}
        )
        for item in items
    ]
    return Page[MessageRead](items=reads, total=total, limit=page.limit, offset=page.offset)
