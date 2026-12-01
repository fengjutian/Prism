from typing import Literal

from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.entities import Agent, Conversation, KnowledgeDocument, Memory, Message, ToolArtifact

_LIMIT = 12


class SearchHit(BaseModel):
    kind: Literal["agent", "conversation", "message", "memory", "document", "artifact"]
    id: str
    agent_id: str | None = None
    conversation_id: str | None = None
    knowledge_base_id: str | None = None
    title: str = ""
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
    hits.extend(_search_memory(db, query))
    hits.extend(_search_documents(db, query))
    hits.extend(_search_artifacts(db, query))
    return hits


def _search_artifacts(db: Session, query: str) -> list[SearchHit]:
    rows = db.execute(
        select(ToolArtifact.id, ToolArtifact.path, ToolArtifact.tool_name)
        .where(or_(
            ToolArtifact.path.icontains(query, autoescape=True),
            ToolArtifact.tool_name.icontains(query, autoescape=True),
        ))
        .order_by(ToolArtifact.created_at.desc(), ToolArtifact.id)
        .limit(_LIMIT)
    )
    return [
        SearchHit(kind="artifact", id=artifact_id, title=path, excerpt=tool_name)
        for artifact_id, path, tool_name in rows
    ]


def _search_memory(db: Session, query: str) -> list[SearchHit]:
    rows = db.execute(
        select(Memory.id, Memory.agent_id, Memory.content)
        .where(Memory.content.icontains(query, autoescape=True))
        .order_by(Memory.created_at.desc(), Memory.id)
        .limit(_LIMIT)
    )
    return [
        SearchHit(kind="memory", id=mid, agent_id=aid, excerpt=_excerpt(content, query))
        for mid, aid, content in rows
    ]


def _search_documents(db: Session, query: str) -> list[SearchHit]:
    rows = db.execute(
        select(
            KnowledgeDocument.id, KnowledgeDocument.knowledge_base_id,
            KnowledgeDocument.name, KnowledgeDocument.content,
        )
        .where(or_(
            KnowledgeDocument.name.icontains(query, autoescape=True),
            KnowledgeDocument.content.icontains(query, autoescape=True),
        ))
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        .limit(_LIMIT)
    )
    return [
        SearchHit(
            kind="document", id=did, knowledge_base_id=bid,
            title=name, excerpt=_excerpt(content, query),
        )
        for did, bid, name, content in rows
    ]
