from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent, Conversation, Message
from app.services.governance import abac

router = APIRouter(prefix="/conversations/{conversation_id}/controls")


class Controls(BaseModel):
    temporary: bool = False
    excluded: list[str] = Field(default_factory=list, max_length=500)
    seconds: int = Field(default=0, ge=0, le=86400)
    calls: int = Field(default=0, ge=0, le=1000)
    turns: int = Field(default=0, ge=0, le=500)


@router.get("", response_model=Controls)
def read_controls(
    conversation_id: str, principal: Principal = Depends(require_permission(READ)), db: Session = Depends(get_db)
):
    chat = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=chat)
    return Controls(**(chat.chat_controls or {}))


@router.put("", response_model=Controls)
def write_controls(
    conversation_id: str,
    payload: Controls,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    chat = get_or_404(db, Conversation, conversation_id, "Conversation")
    abac.enforce(db, principal, action="write", resource_type="conversation", resource=chat)
    agent = get_or_404(db, Agent, chat.agent_id, "Agent")
    abac.enforce_agent_use(db, principal, agent=agent)
    if payload.excluded:
        found = set(
            db.scalars(
                select(Message.id).where(Message.conversation_id == chat.id, Message.id.in_(payload.excluded))
            )
        )
        if found != set(payload.excluded):
            raise AppError(ErrorCode.VALIDATION_ERROR, "消息不属于当前会话", status_code=422)
    chat.chat_controls = payload.model_dump()
    db.commit()
    return payload
