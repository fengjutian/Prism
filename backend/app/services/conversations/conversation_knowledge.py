"""会话绑定的知识库：每轮把检索结果注入 system prompt。

为什么不是在工具里做：`knowledge_search` 需要模型**主动调用**——它可能不调，
或调错库。用户在输入框里挂上知识库，期望是「这一轮它一定看过这些文档」，
所以这里做一次确定性的检索，把片段直接放进上下文；工具仍然保留，模型想深挖
某一段时可以继续调。

预算：最多 5 个库 × 每库 3 条 → 去重后取前 6 条。命中为空时整块不注入，
不给 system 加噪音。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.entities import KnowledgeBase
from app.services.knowledge_base.knowledge import (
    RetrievalHit,
    agent_allowed,
    search_chunks,
)

logger = logging.getLogger(__name__)

MAX_BOUND_BASES = 5
PER_BASE_LIMIT = 3
MAX_INJECTED_HITS = 6


@dataclass(frozen=True)
class KnowledgeBlock:
    """注入结果：文本 + 命中的库数量（用于判定要不要打日志）。"""

    text: str
    bases_used: int
    hits: int
    citations: tuple[dict, ...] = ()


def _describe_base(db: Session, base_id: str) -> KnowledgeBase | None:
    return db.scalar(select(KnowledgeBase).where(KnowledgeBase.id == base_id))


def build_knowledge_block(
    db: Session,
    *,
    knowledge_base_ids: list[str],
    agent_id: str,
    query: str,
) -> KnowledgeBlock:
    """按本轮用户输入检索会话绑定的知识库，拼成一段可注入的上下文。

    单个库检索失败（例如换过嵌入实现、向量不在同一空间）只跳过这个库：
    用户发的消息不该因为一个知识库不可用而整条失败。
    """
    ids = [str(item) for item in knowledge_base_ids][:MAX_BOUND_BASES]
    if not ids:
        return KnowledgeBlock(text="", bases_used=0, hits=0)

    collected: list[tuple[KnowledgeBase, RetrievalHit]] = []
    bases_used = 0
    for base_id in ids:
        base = _describe_base(db, base_id)
        if base is None or not agent_allowed(base, agent_id):
            # 权限在绑定时看不到「谁在用」，这里按策略跳过，不把内容喂进上下文
            logger.warning(
                "conversation knowledge base unavailable",
                extra={"fields": {"knowledge_base_id": base_id, "agent_id": agent_id}},
            )
            continue
        try:
            hits = search_chunks(db, knowledge_base_id=base.id, query=query, limit=PER_BASE_LIMIT)
        except AppError as exc:
            logger.warning(
                "conversation knowledge search failed",
                extra={
                    "fields": {
                        "knowledge_base_id": base_id,
                        "agent_id": agent_id,
                        "error": exc.message,
                    }
                },
            )
            continue
        if hits:
            bases_used += 1
        collected.extend((base, hit) for hit in hits)

    if not collected:
        return KnowledgeBlock(text="", bases_used=0, hits=0)

    collected.sort(key=lambda item: item[1].score, reverse=True)
    lines = [
        "## 会话绑定的知识库检索结果",
        "下面是按本轮问题从会话绑定的知识库中检索到的片段。回答时优先采用它们，"
        "并使用每个片段前的编号（例如 [K1]）标注来源；没有命中时直接说明，不要编造。",
    ]
    seen: set[str] = set()
    citations = []
    for base, hit in collected:
        if hit.chunk_id in seen:
            continue
        seen.add(hit.chunk_id)
        if len(citations) >= MAX_INJECTED_HITS:
            break
        label = f"K{len(citations) + 1}"
        citations.append({
            "label": label, "base_id": base.id, "document_id": hit.document_id,
            "document": hit.document_name, "chunk_id": hit.chunk_id, "seq": hit.seq,
        })
        lines.append(f"[{label}]（{base.name} · {hit.document_name}）{hit.text}")
    return KnowledgeBlock(
        text="\n".join(lines), bases_used=bases_used, hits=len(citations), citations=tuple(citations),
    )
