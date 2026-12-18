"""知识图谱的社区摘要与跨文档全局归纳。

先用连通分量把实体关系图切成若干社区，再让聊天模型为每个社区写一段摘要，
最后基于这些社区摘要生成一条全局归纳。模型不可用时退化为结构化摘要，保证
构建不会因为摘要失败而整体不可用。
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import Principal
from app.core.tenancy import current_tenant
from app.models.entities import now_utc
from app.models.knowledge import (
    KnowledgeDocument,
    KnowledgeGraphCommunity,
    KnowledgeGraphEntity,
    KnowledgeGraphJob,
    KnowledgeGraphRelation,
)
from app.services.governance import abac, sensitivity
from app.services.knowledge_base.embeddings import lexical_features
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import get_model_provider
from app.services.usage_reporting.quota import QuotaScope

logger = logging.getLogger(__name__)

MAX_COMMUNITIES = 12
MAX_SUMMARY_ENTITIES = 30
MAX_SUMMARY_RELATIONS = 40
_MAX_FIELD_CHARS = 200
SUMMARY_PROMPT_VERSION = "community-v2"
_GLOBAL_KEY = "global"


@dataclass(frozen=True)
class CommunityEntity:
    key: str
    name: str
    type: str
    description: str


@dataclass(frozen=True)
class CommunityRelation:
    source: str
    target: str
    label: str
    description: str
    strength: float


@dataclass(frozen=True)
class Community:
    key: str
    title: str
    entities: tuple[CommunityEntity, ...]
    relations: tuple[CommunityRelation, ...]
    entity_keys: frozenset[str]
    document_ids: frozenset[str]
    chunk_ids: frozenset[str]
    sensitivity: str


def _model_name() -> str:
    return (settings.knowledge_graph_model or settings.model_name).strip()


def _clip(value: object, limit: int = _MAX_FIELD_CHARS) -> str:
    return " ".join(str(value or "").split())[:limit]


def _find(parent: dict[str, str], key: str) -> str:
    while parent[key] != key:
        parent[key] = parent[parent[key]]
        key = parent[key]
    return key


def _union(parent: dict[str, str], left: str, right: str) -> None:
    left_root, right_root = _find(parent, left), _find(parent, right)
    if left_root != right_root:
        parent[right_root] = left_root


def detect_communities(db: Session, base_id: str) -> list[Community]:
    entity_rows = list(
        db.execute(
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
    )
    if not entity_rows:
        return []
    relation_rows = list(
        db.scalars(
            select(KnowledgeGraphRelation).where(
                KnowledgeGraphRelation.knowledge_base_id == base_id
            )
        ).all()
    )
    document_levels = {
        row.id: row.sensitivity
        for row in db.execute(
            select(KnowledgeDocument.id, KnowledgeDocument.sensitivity).where(
                KnowledgeDocument.knowledge_base_id == base_id
            )
        ).all()
    }
    entity_documents: dict[str, set[str]] = defaultdict(set)
    entity_chunks: dict[str, set[str]] = defaultdict(set)
    for row in db.execute(
        select(
            KnowledgeGraphEntity.name_key,
            KnowledgeGraphEntity.document_id,
            KnowledgeGraphEntity.chunk_id,
        ).where(KnowledgeGraphEntity.knowledge_base_id == base_id)
    ).all():
        entity_documents[row.name_key].add(row.document_id)
        entity_chunks[row.name_key].add(row.chunk_id)

    parent = {row.name_key: row.name_key for row in entity_rows}
    for relation in relation_rows:
        if relation.source_key in parent and relation.target_key in parent:
            _union(parent, relation.source_key, relation.target_key)
    entities_by_key = {
        row.name_key: CommunityEntity(
            key=row.name_key,
            name=row.name or row.name_key,
            type=row.type or "other",
            description=_clip(row.description),
        )
        for row in entity_rows
    }
    groups: dict[str, list[str]] = defaultdict(list)
    for key in parent:
        groups[_find(parent, key)].append(key)
    relations_by_root: dict[str, list[KnowledgeGraphRelation]] = defaultdict(list)
    for relation in relation_rows:
        root = _find(parent, relation.source_key)
        if root != _find(parent, relation.target_key):
            continue
        relations_by_root[root].append(relation)

    communities: list[Community] = []
    for root, keys in groups.items():
        members = [entities_by_key[key] for key in keys]
        relation_rows = relations_by_root.get(root, [])
        if len(members) < 2 or not relation_rows:
            continue
        members.sort(key=lambda item: (-len(item.key), item.key))
        relation_rows.sort(key=lambda item: (-item.strength, item.source_key, item.target_key))
        keys_sorted = sorted(keys)
        document_ids = {relation.document_id for relation in relation_rows}
        chunk_ids = {relation.chunk_id for relation in relation_rows}
        for key in keys:
            document_ids.update(entity_documents.get(key, set()))
            chunk_ids.update(entity_chunks.get(key, set()))
        community_key = hashlib.sha256("\0".join(keys_sorted).encode()).hexdigest()[:64]
        title = "、".join(item.name for item in members[:3])
        communities.append(
            Community(
                key=community_key,
                title=title,
                entities=tuple(members),
                relations=tuple(
                    CommunityRelation(
                        source=entities_by_key[item.source_key].name
                        if item.source_key in entities_by_key
                        else item.source_key,
                        target=entities_by_key[item.target_key].name
                        if item.target_key in entities_by_key
                        else item.target_key,
                        label=item.label,
                        description=_clip(item.description),
                        strength=item.strength,
                    )
                    for item in relation_rows
                ),
                entity_keys=frozenset(keys_sorted),
                document_ids=frozenset(document_ids),
                chunk_ids=frozenset(chunk_ids),
                sensitivity=sensitivity.max_level(
                    *(document_levels.get(document_id) for document_id in document_ids)
                ),
            )
        )
    communities.sort(key=lambda item: (-len(item.relations), -len(item.entities), item.key))
    return communities[:MAX_COMMUNITIES]


def _fallback_community(community: Community) -> str:
    entity_text = "、".join(item.name for item in community.entities[:8])
    lines = [f"社区包含实体：{entity_text}。"]
    if community.relations:
        relation_text = "；".join(
            f"{item.source} {item.label} {item.target}"
            for item in community.relations[:8]
        )
        lines.append(f"主要关系：{relation_text}。")
    return " ".join(lines)


def _fallback_global(communities: list[Community]) -> str:
    if not communities:
        return ""
    lines = [
        f"图谱共归纳出 {len(communities)} 个社区，以下为各社区主题："
    ]
    lines.extend(f"- {item.title}" for item in communities[:MAX_COMMUNITIES])
    return "\n".join(lines)


def _community_digest(community: Community, model: str) -> str:
    material = "\n".join(
        [
            *[
                f"E\0{item.key}\0{item.name}\0{item.type}\0{item.description}"
                for item in community.entities
            ],
            *[
                f"R\0{item.source}\0{item.label}\0{item.target}\0{item.description}\0{item.strength}"
                for item in community.relations
            ],
        ]
    )
    return hashlib.sha256(
        f"{SUMMARY_PROMPT_VERSION}\0{model}\0{material}".encode()
    ).hexdigest()


def _global_digest(
    communities: list[Community],
    summaries: list[tuple[Community, str]],
    model: str,
) -> str:
    material = "\n".join(
        f"{community.key}\0{_community_digest(community, model)}\0{summary}"
        for community, summary in summaries
    )
    return hashlib.sha256(
        f"{SUMMARY_PROMPT_VERSION}\0{model}\0{material}".encode()
    ).hexdigest()


async def summarize_community(
    db: Session,
    *,
    model: str,
    community: Community,
) -> str:
    entities = "\n".join(
        f"- {item.name}（{item.type}）{item.description}"
        for item in community.entities[:MAX_SUMMARY_ENTITIES]
    )
    relations = "\n".join(
        f"- {item.source} --{item.label}--> {item.target}: {item.description}"
        for item in community.relations[:MAX_SUMMARY_RELATIONS]
    )
    prompt = (
        "你是一个知识图谱摘要器。请基于下面的社区实体与关系写一段简洁的中文摘要，"
        "说明这个社区在讲什么、核心实体之间是什么关系。只输出摘要正文，不要编造。\n\n"
        f"实体：\n{entities}\n\n关系：\n{relations}"
    )
    try:
        gateway = Gateway(
            scope=QuotaScope(tenant_id=current_tenant()),
            db=db,
            default_provider_factory=lambda: get_model_provider(),
        )
        reply = await gateway.generate(
            model=model, messages=[{"role": "user", "content": prompt}]
        )
        text = (reply.text or "").strip()
        return text or _fallback_community(community)
    except Exception:  # noqa: BLE001 - 摘要失败退化为结构化摘要
        logger.warning(
            "knowledge graph community summarization failed; using fallback",
            extra={"fields": {"community_key": community.key}},
            exc_info=True,
        )
        return _fallback_community(community)


async def summarize_global(
    db: Session,
    *,
    model: str,
    communities: list[Community],
    summaries: list[tuple[Community, str]],
) -> str:
    if not communities:
        return ""
    material = "\n".join(
        f"- {community.title}：{summary[:600]}" for community, summary in summaries
    )
    prompt = (
        "你是一个知识图谱全局摘要器。请基于这些社区摘要写一段跨文档的全局归纳，"
        "指出整个知识库的主要主题和社区之间的整体关系。只输出摘要正文，不要编造。\n\n"
        f"社区摘要：\n{material}"
    )
    try:
        gateway = Gateway(
            scope=QuotaScope(tenant_id=current_tenant()),
            db=db,
            default_provider_factory=lambda: get_model_provider(),
        )
        reply = await gateway.generate(
            model=model, messages=[{"role": "user", "content": prompt}]
        )
        text = (reply.text or "").strip()
        return text or _fallback_global(communities)
    except Exception:  # noqa: BLE001 - 摘要失败退化为结构化摘要
        logger.warning(
            "knowledge graph global summarization failed; using fallback",
            exc_info=True,
        )
        return _fallback_global(communities)


async def process_community_job(db: Session, job: KnowledgeGraphJob) -> dict[str, str]:
    base_id = job.knowledge_base_id
    communities = detect_communities(db, base_id)
    job.total_documents = len(communities) + (1 if communities else 0)
    job.total_chunks = 0
    job.processed_documents = 0
    job.processed_chunks = 0
    job.entity_count = 0
    job.relation_count = 0
    db.execute(
        delete(KnowledgeGraphCommunity).where(
            KnowledgeGraphCommunity.knowledge_base_id == base_id
        )
    )
    db.commit()
    if not communities:
        job.status = "succeeded"
        job.finished_at = now_utc()
        db.commit()
        return {"status": "succeeded"}

    model = _model_name()
    summaries: list[tuple[Community, str]] = []
    entity_total = 0
    relation_total = 0
    for community in communities:
        summary = await summarize_community(db, model=model, community=community)
        summaries.append((community, summary))
        db.add(
            KnowledgeGraphCommunity(
                knowledge_base_id=base_id,
                kind="community",
                community_key=community.key,
                title=community.title,
                summary=summary,
                entity_count=len(community.entities),
                relation_count=len(community.relations),
            )
        )
        entity_total += len(community.entities)
        relation_total += len(community.relations)
        job.processed_documents += 1
        job.entity_count = entity_total
        job.relation_count = relation_total
        db.commit()

    global_summary = await summarize_global(
        db, model=model, communities=communities, summaries=summaries
    )
    db.add(
        KnowledgeGraphCommunity(
            knowledge_base_id=base_id,
            kind="global",
            community_key="global",
            title="知识库全局摘要",
            summary=global_summary,
            entity_count=entity_total,
            relation_count=relation_total,
        )
    )
    job.processed_documents += 1
    job.status = "succeeded"
    job.finished_at = now_utc()
    db.commit()
    return {"status": "succeeded"}


def list_communities(db: Session, base_id: str) -> list[KnowledgeGraphCommunity]:
    return list(
        db.scalars(
            select(KnowledgeGraphCommunity)
            .where(KnowledgeGraphCommunity.knowledge_base_id == base_id)
            .order_by(
                KnowledgeGraphCommunity.kind.desc(),
                KnowledgeGraphCommunity.entity_count.desc(),
                KnowledgeGraphCommunity.community_key,
            )
        ).all()
    )
