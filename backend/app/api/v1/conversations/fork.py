"""会话分叉：从某条消息处切开，试另一条走法而不破坏原会话。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.contracts import NOT_FOUND_ERRORS
from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Conversation
from app.schemas.dto import ConversationForkRequest, ConversationForkResult
from app.services.audit.service import AuditService
from app.services.conversations.conversation_fork import fork_conversation
from app.services.governance import abac

router = APIRouter()


@router.post(
    "/conversations/{conversation_id}/fork",
    response_model=ConversationForkResult,
    status_code=status.HTTP_201_CREATED,
    responses=NOT_FOUND_ERRORS,
)
def fork_conversation_route(
    conversation_id: str,
    payload: ConversationForkRequest,
    before: bool = False,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """把会话复制成分支：可从某条消息处切开，试另一条走法而不破坏原会话。"""
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=conversation)
    fork, count = fork_conversation(
        db,
        conversation,
        up_to_message_id=payload.up_to_message_id,
        before=before,
        title=payload.title,
    )
    AuditService(db).record(
        action="conversation.fork",
        actor=principal_actor(principal),
        resource=f"conversation:{fork.id}",
        decision="allow",
        reason="分叉会话",
        detail={"source": conversation.id, "messages": count},
    )
    db.commit()
    db.refresh(fork)
    return ConversationForkResult.model_validate({"conversation": fork, "messages": count})
