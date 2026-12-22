from typing import Literal

from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from app.core.security import Principal

from app.models.entities import (
    Agent,
    Conversation,
    KnowledgeBase,
    KnowledgeDocument,
    Message,
    ToolArtifact,
)
from app.services.artifacts import index as artifact_index
from app.services.artifacts.service import artifact_conversation_filter
from app.services.governance import abac
from app.services.memory_store.library import LibraryStore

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


def search_messages(db: Session, query: str, principal: Principal, agent_id: str, offset: int) -> list[SearchHit]:
    filters = abac.conversation_read_filter(db, principal, Conversation.id)
    rows = db.execute(
        select(Message.id, Message.content, Conversation.id, Conversation.title)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.agent_id == agent_id, Message.content.icontains(query, autoescape=True), *filters)
        .order_by(Message.created_at.desc(), Message.id)
        .offset(offset)
        .limit(25)
    )
    return [
        SearchHit(kind="message", id=mid, agent_id=agent_id, conversation_id=cid,
                  title=title, excerpt=_excerpt(content, query))
        for mid, content, cid, title in rows
    ]


def search_workspace(db: Session, query: str, principal: Principal) -> list[SearchHit]:
    conversation_filter = abac.conversation_read_filter(db, principal, Conversation.id)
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
        .where(Conversation.title.icontains(query, autoescape=True), *conversation_filter)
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
        .where(Message.content.icontains(query, autoescape=True), *conversation_filter)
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
    hits.extend(_search_memory(db, query, principal.tenant_id))
    hits.extend(_search_documents(db, query))
    hits.extend(_search_artifacts(db, query, principal))
    return hits


def _search_artifacts(db: Session, query: str, principal: Principal) -> list[SearchHit]:
    """搜产物：元数据（路径 + 工具名）永远搜，正文只在建了索引时搜。

    元数据这一段与加索引之前逐字节一致；正文命中来自
    `services/artifact_index.py`：子串召回 + FTS5 全文召回，两条并存。
    """
    conversation_filter = artifact_conversation_filter(db, principal)
    statement = (
        select(ToolArtifact)
        .where(or_(
            ToolArtifact.path.icontains(query, autoescape=True),
            ToolArtifact.tool_name.icontains(query, autoescape=True),
        ))
        .where(*conversation_filter)
        .order_by(ToolArtifact.created_at.desc(), ToolArtifact.id)
    )
    rules = abac.load_rules(db, resource_type="artifact", action="read")
    rows = (
        abac.visible(db, principal, action="read", resource_type="artifact",
                     items=db.scalars(statement))[:_LIMIT]
        if rules else db.scalars(statement.limit(_LIMIT))
    )
    hits = [
        SearchHit(kind="artifact", id=row.id, title=row.path, excerpt=row.tool_name)
        for row in rows
    ]
    if not artifact_index.index_enabled():
        return hits

    # 正文命中：产物里写了什么也能搜到。
    known = {hit.id for hit in hits}
    for content_hit in artifact_index.search_content(db, query, limit=_LIMIT):
        if content_hit.artifact_id in known:
            continue
        artifact = db.scalar(select(ToolArtifact).where(
            ToolArtifact.id == content_hit.artifact_id, *conversation_filter,
        ))
        if artifact is None or not abac.decide(
            db, principal, action="read", resource_type="artifact", resource=artifact, rules=rules
        ).allowed:
            continue
        hits.append(
            SearchHit(
                kind="artifact",
                id=content_hit.artifact_id,
                title=content_hit.path,
                excerpt=content_hit.snippet,
            )
        )
    return hits


def _search_memory(db: Session, query: str, tenant_id: str) -> list[SearchHit]:
    items = LibraryStore(db, tenant_id).list_memories(query=query, limit=_LIMIT)[0]
    return [
        SearchHit(
            kind="memory",
            id=item.id,
            agent_id=item.agent_id,
            excerpt=_excerpt(item.content, query),
        )
        for item in items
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
        # 系统库（产物索引）里的文档不在这里出现：它们以「产物」命中出现，
        # 点击直接落到产物本身；指向一个用户看不到的知识库只会是死路。
        .where(
            ~KnowledgeDocument.knowledge_base_id.in_(
                select(KnowledgeBase.id).where(KnowledgeBase.is_system.is_(True))
            )
        )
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
