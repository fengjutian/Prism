"""知识图谱片段抽取缓存。

模型的抽取结果按「片段文本摘要 + 模型」缓存：文档重新索引、整库重建或同一段
文本出现在另一篇文档里时，先命中缓存，不再重复为同一段文字付一次模型调用。
摘要带版本号，提示词或解析规则变化时改版本即可让旧缓存自然失效。
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.knowledge import KnowledgeGraphChunk
from app.services.knowledge_base.graph_extract import ChunkEntity, ChunkGraph, ChunkRelation

logger = logging.getLogger(__name__)

CACHE_VERSION = "1"


def chunk_digest(text: str) -> str:
    return hashlib.sha256(f"{CACHE_VERSION}\0{text}".encode()).hexdigest()


def _encode(result: ChunkGraph) -> dict[str, Any]:
    return {
        "entities": [[item.name, item.type, item.description] for item in result.entities],
        "relations": [
            [item.source, item.target, item.label, item.description, item.strength]
            for item in result.relations
        ],
    }


def _decode(payload: dict[str, Any]) -> ChunkGraph:
    entities = tuple(
        ChunkEntity(name=str(item[0]), type=str(item[1]), description=str(item[2]))
        for item in payload.get("entities", [])
        if isinstance(item, list) and len(item) >= 3
    )
    relations = tuple(
        ChunkRelation(
            source=str(item[0]),
            target=str(item[1]),
            label=str(item[2]),
            description=str(item[3]),
            strength=float(item[4]),
        )
        for item in payload.get("relations", [])
        if isinstance(item, list) and len(item) >= 5
    )
    return ChunkGraph(ordinal=0, entities=entities, relations=relations)


def get(
    db: Session,
    *,
    base_id: str,
    model: str,
    digest: str,
) -> ChunkGraph | None:
    row = db.scalars(
        select(KnowledgeGraphChunk).where(
            KnowledgeGraphChunk.knowledge_base_id == base_id,
            KnowledgeGraphChunk.model == model,
            KnowledgeGraphChunk.digest == digest,
        )
    ).first()
    if row is None:
        return None
    try:
        return _decode(dict(row.payload or {}))
    except (TypeError, ValueError, IndexError):
        logger.warning(
            "ignoring invalid knowledge graph cache entry",
            extra={"fields": {"base_id": base_id, "digest": digest}},
        )
        return None


def put(
    db: Session,
    *,
    base_id: str,
    model: str,
    digest: str,
    result: ChunkGraph,
) -> None:
    payload = _encode(result)
    row = db.scalars(
        select(KnowledgeGraphChunk).where(
            KnowledgeGraphChunk.knowledge_base_id == base_id,
            KnowledgeGraphChunk.model == model,
            KnowledgeGraphChunk.digest == digest,
        )
    ).first()
    if row is None:
        db.add(
            KnowledgeGraphChunk(
                knowledge_base_id=base_id,
                model=model,
                digest=digest,
                payload=payload,
            )
        )
    else:
        row.payload = payload
    db.flush()
