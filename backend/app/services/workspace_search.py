from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Agent, Conversation, Message

_LIMIT = 12


class SearchHit(BaseModel):
    kind: Literal["agent", "conversation", "message"]
    id: str
    agent_id: str
    conversation_id: str | None = None
    title: str
    excerpt: str = ""


def _excerpt(content: str, query: str) -> str:
    start = max(0, content.lower().find(query.lower()) - 55)
    end = start + 180
    return ("…" if start else "") + content[start:end] + ("…" if end < len(content) else "")


def search_workspace(db: Session, query: str) -> list[SearchHit]:
    agents = db.execute(
        select(Agent.id, Agent.name)
        .where(Agent.name.icontains(query, autoescape=True))
        .order_by(Agent.updated_at.desc(), Agent.id)
        .limit(_LIMIT)
    )
    hits = [
        SearchHit(kind="agent", id=agent_id, agent_id=agent_id, title=name)
        for agent_id, name in agents
    ]
    conversations = db.execute(
        select(Conversation.id, Conversation.agent_id, Conversation.title)
        .where(Conversation.title.icontains(query, autoescape=True))
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(_LIMIT)
    )
    hits.extend(
        SearchHit(kind="conversation", id=cid, agent_id=aid, conversation_id=cid, title=title)
        for cid, aid, title in conversations
    )
    messages = db.execute(
        select(Message.id, Message.content, Conversation.id, Conversation.agent_id, Conversation.title)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Message.content.icontains(query, autoescape=True))
        .order_by(Message.created_at.desc(), Message.id)
        .limit(_LIMIT)
    )
    hits.extend(
        SearchHit(
            kind="message", id=mid, agent_id=aid, conversation_id=cid,
            title=title, excerpt=_excerpt(content, query),
        )
        for mid, content, cid, aid, title in messages
    )
    return hits
