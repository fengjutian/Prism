"""知识图谱的构建任务、统计、视图与检索。

图谱是知识库的派生索引：实体与关系按片段落库，读取时按规范化名字合并。
构建是显式动作（POST build），不会在每次检索时调用模型。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import Principal
from app.models.knowledge import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeGraphCommunity,
    KnowledgeGraphDocument,
    KnowledgeGraphEntity,
    KnowledgeGraphJob,
    KnowledgeGraphRelation,
)
from app.services.governance import abac, sensitivity
from app.services.knowledge_base import graph_aliases

logger = logging.getLogger(__name__)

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


def _entity_key(name: str) -> str:
    return " ".join(str(name or "").split()).casefold()


def _allowed_sensitivity(db: Session, principal: Principal | None) -> str:
    if principal is None:
        return sensitivity.HIGHEST
    return abac.member_sensitivity_limit(db, principal)


def _visible_document_ids(
    db: Session,
    base_id: str,
    *,
    principal: Principal | None = None,
    category: str = "",
    source: str = "",
    document_id: str = "",
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> set[str] | None:
    """返回当前主体能看到的文档 id；None 表示不需要额外过滤。

    图谱的实体/关系/摘要都挂在文档上，数据级别也随文档继承。这里先把文档层
    过滤条件与主体的可读级别上限合成一个 id 集合，后续查询统一按它收口。
    """
    has_filters = bool(
        category or source or document_id or created_after is not None or created_before is not None
    )
    if principal is None and not has_filters:
        return None
    allowed = _allowed_sensitivity(db, principal)
    if allowed == sensitivity.HIGHEST and not has_filters:
        return None
    statement = select(KnowledgeDocument.id, KnowledgeDocument.sensitivity).where(
        KnowledgeDocument.knowledge_base_id == base_id
    )
    if category:
        statement = statement.where(KnowledgeDocument.category == category)
    if source:
        statement = statement.where(KnowledgeDocument.source == source)
    if document_id:
        statement = statement.where(KnowledgeDocument.id == document_id)
    if created_after is not None:
        statement = statement.where(KnowledgeDocument.created_at >= created_after)
    if created_before is not None:
        statement = statement.where(KnowledgeDocument.created_at <= created_before)
    return {
        row.id
        for row in db.execute(statement).all()
        if not sensitivity.exceeds(row.sensitivity, allowed)
    }


def _fuzzy_seed_keys(
    rows: list[Any],
    text: str,
    existing: set[str],
    limit: int,
) -> list[str]:
    tokens = [token for token in re.split(r"[\s,，。；;、/]+", text) if len(token) >= 2]
    if not tokens:
        return []
    scored: list[tuple[float, str]] = []
    for row in rows:
        key = row.name_key
        if key in existing or len(key) < 2:
            continue
        score = max(SequenceMatcher(None, key, token).ratio() for token in [*tokens, text])
        if score >= 0.78:
            scored.append((score, key))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [key for _score, key in scored[:limit]]


def _vector_seed_keys(
    rows: list[Any],
    text: str,
    existing: set[str],
    limit: int,
) -> list[str]:
    if not settings.knowledge_graph_vector_linking_enabled:
        return []
    try:
        from app.services.knowledge_base.embeddings import cosine, get_embedding_provider

        candidates = [
            (row.name_key, row.name or row.name_key)
            for row in rows
            if row.name_key not in existing and len(row.name_key) >= 2
        ]
        if not candidates:
            return []
        provider = get_embedding_provider()
        vectors = provider.embed([text, *[name for _key, name in candidates]])
        query_vector = vectors[0]
        scored = [
            (cosine(query_vector, vector), key)
            for (key, _name), vector in zip(candidates, vectors[1:], strict=False)
        ]
        scored = [item for item in scored if item[0] >= 0.35]
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [key for _score, key in scored[:limit]]
    except Exception:  # noqa: BLE001 - 向量链接失败退回纯词面链接
        logger.warning("knowledge graph vector entity linking failed", exc_info=True)
        return []


def _community_map(
    db: Session,
    base_id: str,
    *,
    allowed_level: str,
    allowed_document_ids: set[str] | None,
) -> dict[str, tuple[str, str]]:
    rows = list(
        db.scalars(
            select(KnowledgeGraphCommunity).where(
                KnowledgeGraphCommunity.knowledge_base_id == base_id,
                KnowledgeGraphCommunity.kind == "community",
            )
        ).all()
    )
    mapping: dict[str, tuple[str, str]] = {}
    for row in rows:
        if sensitivity.exceeds(row.sensitivity, allowed_level):
            continue
        document_ids = {str(item) for item in (row.document_ids or [])}
        if allowed_document_ids is not None and document_ids and not document_ids.intersection(allowed_document_ids):
            continue
        for entity_key in row.entity_keys or []:
            mapping[str(entity_key)] = (row.community_key, row.title)
    return mapping


def _chunk_payloads(
    db: Session,
    base_id: str,
    chunk_ids: set[str],
    *,
    limit: int = MAX_SEARCH_CHUNKS,
) -> list[dict[str, Any]]:
    if not chunk_ids:
        return []
    rows = db.scalars(
        select(KnowledgeChunk)
        .where(
            KnowledgeChunk.knowledge_base_id == base_id,
            KnowledgeChunk.id.in_(chunk_ids),
        )
        .order_by(KnowledgeChunk.document_id, KnowledgeChunk.seq)
        .limit(limit)
    ).all()
    document_ids = {row.document_id for row in rows}
    names = (
        {
            row.id: row.name
            for row in db.execute(
                select(KnowledgeDocument.id, KnowledgeDocument.name).where(KnowledgeDocument.id.in_(document_ids))
            ).all()
        }
        if document_ids
        else {}
    )
    return [
        {
            "chunk_id": row.id,
            "document_id": row.document_id,
            "document": names.get(row.document_id, "未命名文档"),
            "seq": row.seq,
            "text": (row.text or "")[:_MAX_PASSAGE_CHARS],
        }
        for row in rows
    ]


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
        kind="graph",
        status=JOB_PENDING,
        total_documents=len(document_ids),
        total_chunks=int(total_chunks),
    )
    db.add(job)
    db.flush()
    return job


def enqueue_community_job(db: Session, base_id: str) -> KnowledgeGraphJob:
    """排队一次社区摘要/全局归纳；同一库已有待办/运行中任务时复用。"""
    existing = db.scalars(
        select(KnowledgeGraphJob)
        .where(
            KnowledgeGraphJob.knowledge_base_id == base_id,
            KnowledgeGraphJob.kind == "communities",
            KnowledgeGraphJob.status.in_([JOB_PENDING, JOB_RUNNING]),
        )
        .order_by(KnowledgeGraphJob.created_at.desc())
        .limit(1)
    ).first()
    if existing is not None:
        return existing
    job = KnowledgeGraphJob(
        knowledge_base_id=base_id,
        kind="communities",
        status=JOB_PENDING,
    )
    db.add(job)
    db.flush()
    return job


def latest_graph_job(db: Session, base_id: str, *, kind: str = "graph") -> KnowledgeGraphJob | None:
    return db.scalars(
        select(KnowledgeGraphJob)
        .where(
            KnowledgeGraphJob.knowledge_base_id == base_id,
            KnowledgeGraphJob.kind == kind,
        )
        .order_by(KnowledgeGraphJob.created_at.desc(), KnowledgeGraphJob.id)
        .limit(1)
    ).first()


def graph_exists(db: Session, base_id: str) -> bool:
    return bool(
        db.scalar(
            select(KnowledgeGraphDocument.id).where(KnowledgeGraphDocument.knowledge_base_id == base_id).limit(1)
        )
    )


def delete_document_graph(db: Session, base_id: str, document_ids: list[str]) -> None:
    """删掉这些文档在源库图谱里的行（跨库移动时用）。"""
    if not document_ids:
        return
    db.execute(
        delete(KnowledgeGraphEntity).where(
            KnowledgeGraphEntity.knowledge_base_id == base_id,
            KnowledgeGraphEntity.document_id.in_(document_ids),
        )
    )
    db.execute(
        delete(KnowledgeGraphRelation).where(
            KnowledgeGraphRelation.knowledge_base_id == base_id,
            KnowledgeGraphRelation.document_id.in_(document_ids),
        )
    )
    db.execute(
        delete(KnowledgeGraphDocument).where(
            KnowledgeGraphDocument.knowledge_base_id == base_id,
            KnowledgeGraphDocument.document_id.in_(document_ids),
        )
    )


def schedule_rebuild_if_present(db: Session, base_id: str) -> KnowledgeGraphJob | None:
    """索引/编辑/移动后，如果这个库已经有图谱，就排一次增量重建。

    图谱行按片段保存，构建时命中片段缓存，所以即使调用整库构建，未变化的
    片段也不会再次调用模型。已有待办/运行中任务时由 `enqueue_graph_job` 复用。
    """
    if not settings.knowledge_graph_enabled or not graph_exists(db, base_id):
        return None
    return enqueue_graph_job(db, base_id)


def graph_stats(
    db: Session,
    base_id: str,
    *,
    principal: Principal | None = None,
) -> dict[str, Any]:
    allowed_ids = _visible_document_ids(db, base_id, principal=principal)
    states_statement = select(KnowledgeGraphDocument.status).where(
        KnowledgeGraphDocument.knowledge_base_id == base_id
    )
    if allowed_ids is not None:
        states_statement = states_statement.where(
            KnowledgeGraphDocument.document_id.in_(allowed_ids)
        )
    states = list(db.scalars(states_statement).all())
    document_statement = select(func.count(KnowledgeDocument.id)).where(
        KnowledgeDocument.knowledge_base_id == base_id,
        KnowledgeDocument.index_status == "ready",
    )
    if allowed_ids is not None:
        document_statement = document_statement.where(KnowledgeDocument.id.in_(allowed_ids))
    document_total = db.scalar(document_statement) or 0
    entity_statement = select(func.count(func.distinct(KnowledgeGraphEntity.name_key))).where(
        KnowledgeGraphEntity.knowledge_base_id == base_id
    )
    if allowed_ids is not None:
        entity_statement = entity_statement.where(
            KnowledgeGraphEntity.document_id.in_(allowed_ids)
        )
    entity_count = db.scalar(entity_statement) or 0
    relation_statement = (
        select(
            KnowledgeGraphRelation.source_key,
            KnowledgeGraphRelation.target_key,
            KnowledgeGraphRelation.label,
        )
        .where(KnowledgeGraphRelation.knowledge_base_id == base_id)
        .distinct()
    )
    if allowed_ids is not None:
        relation_statement = relation_statement.where(
            KnowledgeGraphRelation.document_id.in_(allowed_ids)
        )
    relation_count = (
        db.scalar(select(func.count()).select_from(relation_statement.subquery())) or 0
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


def graph_view(
    db: Session,
    base_id: str,
    *,
    limit: int = 80,
    search: str = "",
    principal: Principal | None = None,
    category: str = "",
    source: str = "",
    document_id: str = "",
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> dict[str, Any]:
    allowed_ids = _visible_document_ids(
        db,
        base_id,
        principal=principal,
        category=category,
        source=source,
        document_id=document_id,
        created_after=created_after,
        created_before=created_before,
    )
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
    if allowed_ids is not None:
        statement = statement.where(KnowledgeGraphEntity.document_id.in_(allowed_ids))
    needle = (search or "").strip()
    if needle:
        statement = statement.where(KnowledgeGraphEntity.name.ilike(f"%{needle}%"))
    rows = db.execute(statement).all()
    keys = [row.name_key for row in rows]
    communities = _community_map(
        db,
        base_id,
        allowed_level=_allowed_sensitivity(db, principal),
        allowed_document_ids=allowed_ids,
    )
    entities = {
        row.name_key: {
            "id": row.name_key,
            "name": row.name or row.name_key,
            "type": row.type or "other",
            "mentions": int(row.mentions),
            "community_key": communities.get(row.name_key, ("", ""))[0],
            "community_title": communities.get(row.name_key, ("", ""))[1],
        }
        for row in rows
    }
    edges: dict[tuple[str, str], dict[str, Any]] = {}
    if keys:
        relation_statement = select(KnowledgeGraphRelation).where(
            KnowledgeGraphRelation.knowledge_base_id == base_id,
            or_(
                KnowledgeGraphRelation.source_key.in_(keys),
                KnowledgeGraphRelation.target_key.in_(keys),
            ),
        )
        if allowed_ids is not None:
            relation_statement = relation_statement.where(
                KnowledgeGraphRelation.document_id.in_(allowed_ids)
            )
        relations = db.scalars(relation_statement).all()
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


def graph_search(
    db: Session,
    base_id: str,
    query: str,
    *,
    limit: int = MAX_FACTS,
    principal: Principal | None = None,
    labels: list[str] | None = None,
    max_hops: int = 2,
    category: str = "",
    source: str = "",
    document_id: str = "",
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    include_communities: bool = True,
) -> dict[str, Any]:
    """按提问匹配实体，返回关系（可多跳）、证据、社区摘要与事实。"""
    text = " ".join((query or "").split()).casefold()
    empty = {"entities": [], "relations": [], "chunks": [], "facts": [], "communities": []}
    if not text or not graph_exists(db, base_id):
        return empty
    allowed_ids = _visible_document_ids(
        db,
        base_id,
        principal=principal,
        category=category,
        source=source,
        document_id=document_id,
        created_after=created_after,
        created_before=created_before,
    )
    label_filter = {str(label).strip().casefold() for label in (labels or []) if str(label).strip()}
    entity_statement = select(
        KnowledgeGraphEntity.name_key,
        func.min(KnowledgeGraphEntity.name).label("name"),
        func.min(KnowledgeGraphEntity.type).label("type"),
        func.min(KnowledgeGraphEntity.description).label("description"),
        func.count(KnowledgeGraphEntity.id).label("mentions"),
    ).where(KnowledgeGraphEntity.knowledge_base_id == base_id)
    if allowed_ids is not None:
        entity_statement = entity_statement.where(KnowledgeGraphEntity.document_id.in_(allowed_ids))
    rows = db.execute(entity_statement.group_by(KnowledgeGraphEntity.name_key)).all()
    names = {row.name_key: row.name or row.name_key for row in rows}
    aliases = graph_aliases.resolve_map(db, base_id)
    expanded = {
        row.name_key
        for row in rows
        if len(row.name_key) >= 2 and row.name_key in text
    }
    for alias_key, (canonical_key, _canonical_name) in aliases.items():
        if alias_key in text or canonical_key in text:
            expanded.add(alias_key)
            expanded.add(canonical_key)
    if len(expanded) < MAX_SEEDS:
        expanded.update(
            _fuzzy_seed_keys(rows, text, expanded, MAX_SEEDS - len(expanded))
        )
    if not expanded:
        expanded.update(_vector_seed_keys(rows, text, expanded, MAX_SEEDS))
    seeds = sorted(expanded, key=lambda key: (-len(key), key))[:MAX_SEEDS]

    hops = max(1, min(int(max_hops or 1), 3))
    selected: dict[str, tuple[KnowledgeGraphRelation, int]] = {}
    if seeds:
        frontier = set(seeds)
        visited_nodes = set(seeds)
        for hop in range(1, hops + 1):
            if not frontier:
                break
            relation_statement = select(KnowledgeGraphRelation).where(
                KnowledgeGraphRelation.knowledge_base_id == base_id,
                or_(
                    KnowledgeGraphRelation.source_key.in_(frontier),
                    KnowledgeGraphRelation.target_key.in_(frontier),
                ),
            )
            if allowed_ids is not None:
                relation_statement = relation_statement.where(
                    KnowledgeGraphRelation.document_id.in_(allowed_ids)
                )
            if label_filter:
                relation_statement = relation_statement.where(
                    func.lower(KnowledgeGraphRelation.label).in_(sorted(label_filter))
                )
            hop_rows = db.scalars(
                relation_statement.order_by(
                    KnowledgeGraphRelation.strength.desc(), KnowledgeGraphRelation.id
                ).limit(max(limit * 4, 16))
            ).all()
            next_frontier: set[str] = set()
            for relation in hop_rows:
                if relation.id in selected:
                    continue
                selected[relation.id] = (relation, hop)
                other = (
                    relation.target_key
                    if relation.source_key in frontier
                    else relation.source_key
                )
                if other not in visited_nodes:
                    visited_nodes.add(other)
                    if hop < hops:
                        next_frontier.add(other)
            frontier = next_frontier
    relations_with_hops = sorted(
        selected.values(),
        key=lambda item: (
            -(item[0].strength - 0.75 * (item[1] - 1)),
            item[1],
            item[0].id,
        ),
    )[: max(1, limit)]
    relations = [relation for relation, _hop in relations_with_hops]

    facts: list[str] = []
    for relation in relations:
        source_name = names.get(relation.source_key, relation.source_key)
        target_name = names.get(relation.target_key, relation.target_key)
        line = f"{source_name} -> {relation.label} -> {target_name}"
        facts.append(f"{line}: {relation.description}" if relation.description else line)

    chunk_ids = {relation.chunk_id for relation in relations}
    if seeds:
        entity_chunk_statement = select(KnowledgeGraphEntity.chunk_id).where(
            KnowledgeGraphEntity.knowledge_base_id == base_id,
            KnowledgeGraphEntity.name_key.in_(seeds),
        )
        if allowed_ids is not None:
            entity_chunk_statement = entity_chunk_statement.where(
                KnowledgeGraphEntity.document_id.in_(allowed_ids)
            )
        chunk_ids.update(db.scalars(entity_chunk_statement).all())

    communities: list[dict[str, Any]] = []
    if include_communities:
        from app.services.knowledge_base import graph_reports

        communities = graph_reports.search_communities(
            db,
            base_id,
            query,
            limit=4,
            principal=principal,
            allowed_document_ids=allowed_ids,
        )
        for community in communities:
            chunk_ids.update(str(item) for item in community.get("chunk_ids", []) if item)
    chunks = _chunk_payloads(
        db,
        base_id,
        chunk_ids,
        limit=max(MAX_SEARCH_CHUNKS, 10) if communities else MAX_SEARCH_CHUNKS,
    )
    chunk_map = {chunk["chunk_id"]: chunk for chunk in chunks}
    for community in communities:
        community["chunks"] = [
            chunk_map[chunk_id]
            for chunk_id in community.get("chunk_ids", [])
            if chunk_id in chunk_map
        ]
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
                "chunk_id": relation.chunk_id,
                "document_id": relation.document_id,
                "hop": hop,
            }
            for relation, hop in relations_with_hops
        ],
        "chunks": chunks,
        "facts": facts,
        "communities": communities,
    }


def graph_entity(
    db: Session,
    base_id: str,
    name: str,
    *,
    principal: Principal | None = None,
) -> dict[str, Any] | None:
    """一个实体的详情：汇总名字、类型、描述、相邻关系和证据片段。"""
    raw_key = _entity_key(name)
    if not raw_key:
        return None
    allowed_ids = _visible_document_ids(db, base_id, principal=principal)
    aliases = graph_aliases.resolve_map(db, base_id)
    key, _ = graph_aliases.resolve_entity(name, aliases)
    candidates = [key]
    if raw_key != key:
        candidates.append(raw_key)
    row = None
    for candidate in candidates:
        entity_statement = (
            select(
                KnowledgeGraphEntity.name_key,
                func.min(KnowledgeGraphEntity.name).label("name"),
                func.min(KnowledgeGraphEntity.type).label("type"),
                func.min(KnowledgeGraphEntity.description).label("description"),
                func.count(KnowledgeGraphEntity.id).label("mentions"),
            )
            .where(
                KnowledgeGraphEntity.knowledge_base_id == base_id,
                KnowledgeGraphEntity.name_key == candidate,
            )
            .group_by(KnowledgeGraphEntity.name_key)
        )
        if allowed_ids is not None:
            entity_statement = entity_statement.where(
                KnowledgeGraphEntity.document_id.in_(allowed_ids)
            )
        row = db.execute(entity_statement).first()
        if row is not None:
            key = candidate
            break
    if row is None:
        return None
    relation_statement = select(KnowledgeGraphRelation).where(
        KnowledgeGraphRelation.knowledge_base_id == base_id,
        or_(
            KnowledgeGraphRelation.source_key == key,
            KnowledgeGraphRelation.target_key == key,
        ),
    )
    if allowed_ids is not None:
        relation_statement = relation_statement.where(
            KnowledgeGraphRelation.document_id.in_(allowed_ids)
        )
    relations = list(
        db.scalars(
            relation_statement.order_by(
                KnowledgeGraphRelation.strength.desc(), KnowledgeGraphRelation.id
            ).limit(50)
        ).all()
    )
    endpoint_keys = {key}
    for relation in relations:
        endpoint_keys.add(relation.source_key)
        endpoint_keys.add(relation.target_key)
    names_statement = (
        select(
            KnowledgeGraphEntity.name_key,
            func.min(KnowledgeGraphEntity.name).label("name"),
        )
        .where(
            KnowledgeGraphEntity.knowledge_base_id == base_id,
            KnowledgeGraphEntity.name_key.in_(endpoint_keys),
        )
        .group_by(KnowledgeGraphEntity.name_key)
    )
    if allowed_ids is not None:
        names_statement = names_statement.where(
            KnowledgeGraphEntity.document_id.in_(allowed_ids)
        )
    names = {
        item.name_key: item.name or item.name_key
        for item in db.execute(names_statement).all()
    }
    chunk_statement = select(KnowledgeGraphEntity.chunk_id).where(
        KnowledgeGraphEntity.knowledge_base_id == base_id,
        KnowledgeGraphEntity.name_key == key,
    )
    if allowed_ids is not None:
        chunk_statement = chunk_statement.where(
            KnowledgeGraphEntity.document_id.in_(allowed_ids)
        )
    chunk_ids = set(db.scalars(chunk_statement).all())
    chunk_ids.update(relation.chunk_id for relation in relations)
    return {
        "entity": {
            "id": row.name_key,
            "name": row.name or row.name_key,
            "type": row.type or "other",
            "description": row.description or "",
            "mentions": int(row.mentions),
        },
        "relations": [
            {
                "source": names.get(relation.source_key, relation.source_key),
                "target": names.get(relation.target_key, relation.target_key),
                "label": relation.label,
                "description": relation.description,
                "strength": relation.strength,
                "chunk_id": relation.chunk_id,
                "document_id": relation.document_id,
            }
            for relation in relations
        ],
        "chunks": _chunk_payloads(db, base_id, chunk_ids, limit=10),
    }
