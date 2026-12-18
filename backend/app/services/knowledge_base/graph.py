"""知识图谱的构建任务、统计、视图与检索。

图谱是知识库的派生索引：实体与关系按片段落库，读取时按规范化名字合并。
构建是显式动作（POST build），不会在每次检索时调用模型。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.knowledge import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeGraphDocument,
    KnowledgeGraphEntity,
    KnowledgeGraphJob,
    KnowledgeGraphRelation,
)

JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_FAILED = "failed"

DOC_PENDING = "pending"
DOC_PROCESSING = "processing"
DOC_READY = "ready"
DOC_FAILED = "failed"

MAX_SEEDS = 8
MAX_FACTS = 8
MAX_SEARCH_CHUNKS = 6
_MAX_PASSAGE_CHARS = 600


def enqueue_graph_job(db: Session, base_id: str) -> KnowledgeGraphJob:
    """排队一次构建；同一知识库已有待办/运行中的任务时复用。"""
    existing = db.scalars(
        select(KnowledgeGraphJob)
        .where(
            KnowledgeGraphJob.knowledge_base_id == base_id,
            KnowledgeGraphJob.status.in_([JOB_PENDING, JOB_RUNNING]),
        )
        .order_by(KnowledgeGraphJob.created_at.desc())
        .limit(1)
    ).first()
    if existing is not None:
        return existing
    document_ids = list(
        db.scalars(
            select(KnowledgeDocument.id).where(
                KnowledgeDocument.knowledge_base_id == base_id,
                KnowledgeDocument.index_status == "ready",
            )
        ).all()
    )
    total_chunks = 0
    if document_ids:
        total_chunks = (
            db.scalar(
                select(func.count(KnowledgeChunk.id)).where(
                    KnowledgeChunk.knowledge_base_id == base_id,
                    KnowledgeChunk.document_id.in_(document_ids),
                )
            )
            or 0
        )
    job = KnowledgeGraphJob(
        knowledge_base_id=base_id,
        status=JOB_PENDING,
        total_documents=len(document_ids),
        total_chunks=int(total_chunks),
    )
    db.add(job)
    db.flush()
    return job


def latest_graph_job(db: Session, base_id: str) -> KnowledgeGraphJob | None:
    return db.scalars(
        select(KnowledgeGraphJob)
        .where(KnowledgeGraphJob.knowledge_base_id == base_id)
        .order_by(KnowledgeGraphJob.created_at.desc(), KnowledgeGraphJob.id)
        .limit(1)
    ).first()


def graph_exists(db: Session, base_id: str) -> bool:
    return bool(
        db.scalar(
            select(KnowledgeGraphDocument.id)
            .where(KnowledgeGraphDocument.knowledge_base_id == base_id)
            .limit(1)
        )
    )


def graph_stats(db: Session, base_id: str) -> dict[str, Any]:
    states = list(
        db.scalars(
            select(KnowledgeGraphDocument.status).where(
                KnowledgeGraphDocument.knowledge_base_id == base_id
            )
        ).all()
    )
    document_total = (
        db.scalar(
            select(func.count(KnowledgeDocument.id)).where(
                KnowledgeDocument.knowledge_base_id == base_id,
                KnowledgeDocument.index_status == "ready",
            )
        )
        or 0
    )
    entity_count = (
        db.scalar(
            select(func.count(func.distinct(KnowledgeGraphEntity.name_key))).where(
                KnowledgeGraphEntity.knowledge_base_id == base_id
            )
        )
        or 0
    )
    relation_count = (
        db.scalar(
            select(func.count()).select_from(
                select(
                    KnowledgeGraphRelation.source_key,
                    KnowledgeGraphRelation.target_key,
                    KnowledgeGraphRelation.label,
                )
                .where(KnowledgeGraphRelation.knowledge_base_id == base_id)
                .distinct()
                .subquery()
            )
        )
        or 0
    )
    return {
        "built": bool(states),
        "documents_total": int(document_total),
        "documents_ready": states.count(DOC_READY),
        "documents_partial": 0,
        "documents_pending": states.count(DOC_PENDING) + states.count(DOC_PROCESSING),
        "documents_failed": states.count(DOC_FAILED),
        "entities": int(entity_count),
        "relations": int(relation_count),
    }


def graph_view(db: Session, base_id: str, *, limit: int = 80, search: str = "") -> dict[str, Any]:
    statement = (
        select(
            KnowledgeGraphEntity.name_key,
            func.min(KnowledgeGraphEntity.name).label("name"),
            func.min(KnowledgeGraphEntity.type).label("type"),
            func.count(KnowledgeGraphEntity.id).label("mentions"),
        )
        .where(KnowledgeGraphEntity.knowledge_base_id == base_id)
        .group_by(KnowledgeGraphEntity.name_key)
        .order_by(func.count(KnowledgeGraphEntity.id).desc(), KnowledgeGraphEntity.name_key)
        .limit(max(1, min(limit, 300)))
    )
    needle = (search or "").strip()
    if needle:
        statement = statement.where(KnowledgeGraphEntity.name.ilike(f"%{needle}%"))
    rows = db.execute(statement).all()
    keys = [row.name_key for row in rows]
    entities = {
        row.name_key: {
            "id": row.name_key,
            "name": row.name or row.name_key,
            "type": row.type or "other",
            "mentions": int(row.mentions),
        }
        for row in rows
    }
    edges: dict[tuple[str, str], dict[str, Any]] = {}
    if keys:
        relations = db.scalars(
            select(KnowledgeGraphRelation).where(
                KnowledgeGraphRelation.knowledge_base_id == base_id,
                or_(
                    KnowledgeGraphRelation.source_key.in_(keys),
                    KnowledgeGraphRelation.target_key.in_(keys),
                ),
            )
        ).all()
        for relation in relations:
            pair = (relation.source_key, relation.target_key)
            edge = edges.get(pair) or edges.get((pair[1], pair[0]))
            if edge is None:
                edges[pair] = {
                    "source": relation.source_key,
                    "target": relation.target_key,
                    "labels": [relation.label],
                    "weight": relation.strength,
                }
            else:
                edge["weight"] += relation.strength
                if relation.label not in edge["labels"] and len(edge["labels"]) < 3:
                    edge["labels"].append(relation.label)
    degrees: dict[str, int] = {}
    for edge in edges.values():
        for end in (edge["source"], edge["target"]):
            degrees[end] = degrees.get(end, 0) + 1
    nodes = []
    for key in keys:
        if key in entities:
            entities[key]["degree"] = degrees.get(key, 0)
            nodes.append(entities[key])
    return {"nodes": nodes, "edges": list(edges.values())}


def graph_search(db: Session, base_id: str, query: str, *, limit: int = MAX_FACTS) -> dict[str, Any]:
    """按提问里出现的实体名查关系与证据片段；没有图谱时返回空结果。"""
    text = " ".join((query or "").split()).casefold()
    if not text or not graph_exists(db, base_id):
        return {"entities": [], "relations": [], "chunks": [], "facts": []}

    rows = db.execute(
        select(
            KnowledgeGraphEntity.name_key,
            func.min(KnowledgeGraphEntity.name).label("name"),
            func.min(KnowledgeGraphEntity.type).label("type"),
            func.min(KnowledgeGraphEntity.description).label("description"),
            func.count(KnowledgeGraphEntity.id).label("mentions"),
        )
        .where(KnowledgeGraphEntity.knowledge_base_id == base_id)
        .group_by(KnowledgeGraphEntity.name_key)
    ).all()
    names = {row.name_key: row.name or row.name_key for row in rows}
    seeds = sorted(
        [row.name_key for row in rows if len(row.name_key) >= 2 and row.name_key in text],
        key=lambda key: (-len(key), key),
    )[:MAX_SEEDS]
    if not seeds:
        return {"entities": [], "relations": [], "chunks": [], "facts": []}

    relations = list(
        db.scalars(
            select(KnowledgeGraphRelation)
            .where(
                KnowledgeGraphRelation.knowledge_base_id == base_id,
                or_(
                    KnowledgeGraphRelation.source_key.in_(seeds),
                    KnowledgeGraphRelation.target_key.in_(seeds),
                ),
            )
            .order_by(KnowledgeGraphRelation.strength.desc(), KnowledgeGraphRelation.id)
            .limit(max(1, limit))
        ).all()
    )
    facts: list[str] = []
    for relation in relations:
        source = names.get(relation.source_key, relation.source_key)
        target = names.get(relation.target_key, relation.target_key)
        line = f"{source} -> {relation.label} -> {target}"
        facts.append(f"{line}: {relation.description}" if relation.description else line)

    chunk_ids = {relation.chunk_id for relation in relations}
    entity_chunks = db.scalars(
        select(KnowledgeGraphEntity.chunk_id).where(
            KnowledgeGraphEntity.knowledge_base_id == base_id,
            KnowledgeGraphEntity.name_key.in_(seeds),
        )
    ).all()
    chunk_ids.update(entity_chunks)
    chunks: list[dict[str, Any]] = []
    if chunk_ids:
        document_names = {
            row.id: row.name
            for row in db.execute(
                select(KnowledgeDocument.id, KnowledgeDocument.name).where(
                    KnowledgeDocument.id.in_(
                        select(KnowledgeChunk.document_id).where(KnowledgeChunk.id.in_(chunk_ids))
                    )
                )
            ).all()
        }
        chunk_rows = db.scalars(
            select(KnowledgeChunk)
            .where(KnowledgeChunk.id.in_(chunk_ids))
            .order_by(KnowledgeChunk.document_id, KnowledgeChunk.seq)
            .limit(MAX_SEARCH_CHUNKS)
        ).all()
        for row in chunk_rows:
            chunks.append(
                {
                    "chunk_id": row.id,
                    "document_id": row.document_id,
                    "document": document_names.get(row.document_id, "未命名文档"),
                    "seq": row.seq,
                    "text": (row.text or "")[:_MAX_PASSAGE_CHARS],
                }
            )
    matched = [
        {
            "id": row.name_key,
            "name": row.name or row.name_key,
            "type": row.type or "other",
            "description": row.description or "",
            "mentions": int(row.mentions),
        }
        for row in rows
        if row.name_key in seeds
    ]
    return {
        "entities": matched,
        "relations": [
            {
                "source": names.get(relation.source_key, relation.source_key),
                "target": names.get(relation.target_key, relation.target_key),
                "label": relation.label,
                "description": relation.description,
                "strength": relation.strength,
            }
            for relation in relations
        ],
        "chunks": chunks,
        "facts": facts,
    }
