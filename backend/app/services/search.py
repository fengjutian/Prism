"""全局搜索：一次查询跨会话、消息、Agent、工具、知识库。

为什么要有：平台攒下的东西散在不同视图里——会话在"对话"，工具在"工具"，
文档在"知识库"。用户想找"上周谁在哪句话里提过这个报错"时，只能一个视图
一个视图翻。

口径要如实，不要装：

- **子串匹配，不是分词也不是语义检索。** 认不出"同义词"（搜"报错"找不到
  "exception"），但不会漏掉字面命中，而且不需要额外索引与依赖。要语义检索
  得先有 embedding 服务，那是另一件事。
- **只在本租户内搜。** 靠 ORM 层的 `with_loader_criteria` 强制，不靠每条
  查询手写 `where(tenant_id == ...)`——手写必漏，漏一次就是跨租户泄露。
- **结果有上限，满了就说满了。** 每类各自封顶，`truncated=True` 表示
  "还有更多没显示"，不装作"全都在这儿了"。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import (
    Agent,
    Conversation,
    KnowledgeBase,
    KnowledgeDocument,
    Message,
    ToolDefinition,
)

# 允许搜索的范围
SCOPES = ("all", "messages", "conversations", "agents", "tools", "knowledge")

# 关键词最短长度：1 个字符会命中几乎所有内容，扫全表却找不到什么
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 200

# 每类最多取多少条候选（再按相关度与时间合并、截断）
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
PER_KIND_CAP = 100

# 命中处前后各留多少字符做上下文
SNIPPET_RADIUS = 60


@dataclass(frozen=True)
class SearchHit:
    """一条命中。"""

    kind: str
    id: str
    title: str
    snippet: str
    conversation_id: str | None = None
    agent_id: str | None = None
    knowledge_base_id: str | None = None
    created_at: datetime | None = None
    # 相关度：3 标题完全一致 / 2 标题前缀 / 1 标题包含 / 0 只在正文里
    score: int = 0


@dataclass(frozen=True)
class SearchResult:
    query: str
    hits: list[SearchHit]
    truncated: bool
    limit: int

    @property
    def total(self) -> int:
        return len(self.hits)


def _like_pattern(query: str) -> str:
    """把关键词转成 LIKE 的 pattern。

    `%` 和 `_` 在 LIKE 里是通配符，用户搜一个 `%` 不该变成"匹配所有"。
    """
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _snippet(content: str, query: str) -> str:
    """截出命中位置前后的一段，带省略号。"""
    if not content:
        return ""
    index = content.lower().find(query.lower())
    if index < 0:
        return content[: SNIPPET_RADIUS * 2]
    start = max(0, index - SNIPPET_RADIUS)
    end = min(len(content), index + len(query) + SNIPPET_RADIUS)
    head = "…" if start > 0 else ""
    tail = "…" if end < len(content) else ""
    return f"{head}{content[start:end]}{tail}"


def _score(title: str, query: str, in_body: bool) -> int:
    """相关度打分：标题命中比正文命中更值钱。"""
    lowered = title.lower()
    target = query.lower()
    if lowered == target:
        return 3
    if lowered.startswith(target):
        return 2
    if target in lowered:
        return 1
    return 0 if in_body else 0


def _conversation_titles(db: Session, conversation_ids: set[str]) -> dict[str, str]:
    """一次查完会话标题，别在循环里一条条查。"""
    if not conversation_ids:
        return {}
    rows = db.scalars(
        select(Conversation).where(Conversation.id.in_(conversation_ids))
    ).all()
    return {row.id: row.title for row in rows}


def _search_messages(
    db: Session, *, query: str, cap: int
) -> tuple[list[SearchHit], bool]:
    pattern = _like_pattern(query)
    rows = db.scalars(
        select(Message)
        .where(
            Message.role.in_(("user", "assistant")),
            Message.content.ilike(pattern, escape="\\"),
        )
        .order_by(Message.created_at.desc(), Message.id)
        .limit(cap + 1)
    ).all()
    truncated = len(rows) > cap
    rows = rows[:cap]
    titles = _conversation_titles(db, {row.conversation_id for row in rows})
    hits = [
        SearchHit(
            kind="message",
            id=row.id,
            title=titles.get(row.conversation_id, "会话"),
            snippet=_snippet(row.content, query),
            conversation_id=row.conversation_id,
            created_at=row.created_at,
            score=0,
        )
        for row in rows
    ]
    return hits, truncated


def _search_conversations(
    db: Session, *, query: str, cap: int
) -> tuple[list[SearchHit], bool]:
    pattern = _like_pattern(query)
    rows = db.scalars(
        select(Conversation)
        .where(Conversation.title.ilike(pattern, escape="\\"))
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(cap + 1)
    ).all()
    truncated = len(rows) > cap
    hits = [
        SearchHit(
            kind="conversation",
            id=row.id,
            title=row.title,
            snippet="",
            agent_id=row.agent_id,
            created_at=row.created_at,
            score=_score(row.title, query, False),
        )
        for row in rows[:cap]
    ]
    return hits, truncated


def _search_agents(
    db: Session, *, query: str, cap: int
) -> tuple[list[SearchHit], bool]:
    pattern = _like_pattern(query)
    rows = db.scalars(
        select(Agent)
        .where(
            Agent.name.ilike(pattern, escape="\\")
            | Agent.description.ilike(pattern, escape="\\")
        )
        .order_by(Agent.updated_at.desc(), Agent.id)
        .limit(cap + 1)
    ).all()
    truncated = len(rows) > cap
    hits = []
    for row in rows[:cap]:
        description = row.description or ""
        hits.append(
            SearchHit(
                kind="agent",
                id=row.id,
                title=row.name,
                snippet=_snippet(description, query) if description else "",
                agent_id=row.id,
                created_at=row.created_at,
                score=_score(row.name, query, query.lower() in description.lower()),
            )
        )
    return hits, truncated


def _search_tools(
    db: Session, *, query: str, cap: int
) -> tuple[list[SearchHit], bool]:
    pattern = _like_pattern(query)
    rows = db.scalars(
        select(ToolDefinition)
        .where(
            ToolDefinition.name.ilike(pattern, escape="\\")
            | ToolDefinition.description.ilike(pattern, escape="\\")
        )
        .order_by(ToolDefinition.name)
        .limit(cap + 1)
    ).all()
    truncated = len(rows) > cap
    hits = []
    for row in rows[:cap]:
        description = row.description or ""
        hits.append(
            SearchHit(
                kind="tool",
                id=row.id,
                title=row.name,
                snippet=_snippet(description, query) if description else "",
                created_at=row.created_at,
                score=_score(row.name, query, query.lower() in description.lower()),
            )
        )
    return hits, truncated


def _search_knowledge(
    db: Session, *, query: str, cap: int
) -> tuple[list[SearchHit], bool]:
    """知识库文档与知识库本身。"""
    pattern = _like_pattern(query)
    truncated = False
    hits: list[SearchHit] = []

    doc_rows = db.scalars(
        select(KnowledgeDocument)
        .where(
            KnowledgeDocument.name.ilike(pattern, escape="\\")
            | KnowledgeDocument.content.ilike(pattern, escape="\\")
        )
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        .limit(cap + 1)
    ).all()
    if len(doc_rows) > cap:
        truncated = True
    for row in doc_rows[:cap]:
        hits.append(
            SearchHit(
                kind="knowledge_document",
                id=row.id,
                title=row.name,
                snippet=_snippet(row.content, query),
                knowledge_base_id=row.knowledge_base_id,
                created_at=row.created_at,
                score=_score(row.name, query, query.lower() in row.content.lower()),
            )
        )

    base_rows = db.scalars(
        select(KnowledgeBase)
        .where(
            KnowledgeBase.name.ilike(pattern, escape="\\")
            | KnowledgeBase.description.ilike(pattern, escape="\\")
        )
        .order_by(KnowledgeBase.created_at.desc(), KnowledgeBase.id)
        .limit(cap + 1)
    ).all()
    if len(base_rows) > cap:
        truncated = True
    for row in base_rows[:cap]:
        description = row.description or ""
        hits.append(
            SearchHit(
                kind="knowledge_base",
                id=row.id,
                title=row.name,
                snippet=_snippet(description, query) if description else "",
                knowledge_base_id=row.id,
                created_at=row.created_at,
                score=_score(row.name, query, query.lower() in description.lower()),
            )
        )
    return hits, truncated


_SEARCHERS = {
    "messages": _search_messages,
    "conversations": _search_conversations,
    "agents": _search_agents,
    "tools": _search_tools,
    "knowledge": _search_knowledge,
}


def search(
    db: Session,
    *,
    query: str,
    scope: str = "all",
    limit: int = DEFAULT_LIMIT,
) -> SearchResult:
    """跨会话、消息、Agent、工具、知识库搜一遍。

    `scope="all"` 时每类各取一份候选，合并后按「相关度 → 时间」排序，
    最后截到 `limit` 条。某类自己就超过上限时 `truncated=True`——
    结果没截断但还有更多，这两件事要分得清。
    """
    cleaned = " ".join(query.split())
    if len(cleaned) < MIN_QUERY_LENGTH:
        raise ValueError(f"搜索词至少 {MIN_QUERY_LENGTH} 个字符")
    if len(cleaned) > MAX_QUERY_LENGTH:
        cleaned = cleaned[:MAX_QUERY_LENGTH]

    limit = max(1, min(limit, MAX_LIMIT))
    cap = max(limit, min(PER_KIND_CAP, limit * 5))

    targets = list(_SEARCHERS) if scope == "all" else [scope]
    hits: list[SearchHit] = []
    truncated = False
    for name in targets:
        finder = _SEARCHERS[name]
        found, was_truncated = finder(db, query=cleaned, cap=cap)
        hits.extend(found)
        truncated = truncated or was_truncated

    # 相关度高的在前；同样相关度时新的在前
    hits.sort(
        key=lambda hit: (
            -hit.score,
            -(hit.created_at.timestamp() if hit.created_at else 0.0),
            hit.kind,
            hit.id,
        )
    )
    if len(hits) > limit:
        hits = hits[:limit]
        truncated = True
    return SearchResult(query=cleaned, hits=hits, truncated=truncated, limit=limit)
