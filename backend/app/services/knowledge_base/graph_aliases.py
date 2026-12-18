"""知识图谱实体别名规则。

别名只影响「读到时先归并成哪个规范实体」：新抽取落库前会解析别名，已有图谱
在规则变化后会排队重建；查询阶段也会把提问里的别名扩展到规范实体和别名键，
避免重建完成前完全搜不到。
"""

from __future__ import annotations

import logging
from difflib import SequenceMatcher

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.models.knowledge import (
    KnowledgeDocument,
    KnowledgeGraphAlias,
    KnowledgeGraphEntity,
    KnowledgeGraphRelation,
)
from app.services.governance import abac, sensitivity

logger = logging.getLogger(__name__)


def entity_key(name: str) -> str:
    return " ".join(str(name or "").split()).casefold()


def _display(name: str) -> str:
    return " ".join(str(name or "").split())[:255]


def resolve_map(db: Session, base_id: str) -> dict[str, tuple[str, str]]:
    """alias_key -> (最终规范 key, 规范展示名)；链式别名会被压平。"""
    rows = list(
        db.scalars(
            select(KnowledgeGraphAlias).where(
                KnowledgeGraphAlias.knowledge_base_id == base_id
            )
        ).all()
    )
    raw = {row.alias_key: (row.canonical_key, row.canonical_name) for row in rows}
    resolved: dict[str, tuple[str, str]] = {}
    for key in raw:
        current_key, current_name = raw[key]
        seen = {key}
        while current_key in raw and current_key not in seen:
            seen.add(current_key)
            current_key, current_name = raw[current_key]
        if current_key in seen:
            resolved[key] = (key, key)
        else:
            resolved[key] = (current_key, current_name)
    return resolved


def resolve_entity(name: str, aliases: dict[str, tuple[str, str]]) -> tuple[str, str]:
    key = entity_key(name)
    if key in aliases:
        return aliases[key]
    return key, _display(name)


def list_aliases(db: Session, base_id: str) -> list[KnowledgeGraphAlias]:
    return list(
        db.scalars(
            select(KnowledgeGraphAlias)
            .where(KnowledgeGraphAlias.knowledge_base_id == base_id)
            .order_by(KnowledgeGraphAlias.alias_key)
        ).all()
    )


def upsert_alias(
    db: Session,
    *,
    base_id: str,
    alias_name: str,
    canonical_name: str,
) -> KnowledgeGraphAlias:
    alias_key = entity_key(alias_name)
    canonical_key = entity_key(canonical_name)
    if not alias_key or not canonical_key:
        raise AppError(ErrorCode.VALIDATION_ERROR, "别名和规范名不能为空", status_code=422)
    if alias_key == canonical_key:
        raise AppError(ErrorCode.VALIDATION_ERROR, "别名与规范名不能相同", status_code=422)

    aliases = resolve_map(db, base_id)
    if canonical_key in aliases:
        canonical_key, canonical_name = aliases[canonical_key]
    trial = dict(aliases)
    trial[alias_key] = (canonical_key, _display(canonical_name))
    # 添加这条规则后如果出现环，直接拒绝，而不是留下无法收敛的别名。
    current = canonical_key
    seen = {alias_key, current}
    while current in trial:
        current = trial[current][0]
        if current in seen:
            raise AppError(ErrorCode.VALIDATION_ERROR, "别名规则形成循环", status_code=422)
        seen.add(current)

    row = db.scalars(
        select(KnowledgeGraphAlias).where(
            KnowledgeGraphAlias.knowledge_base_id == base_id,
            KnowledgeGraphAlias.alias_key == alias_key,
        )
    ).first()
    if row is None:
        row = KnowledgeGraphAlias(
            knowledge_base_id=base_id,
            alias_key=alias_key,
            alias_name=_display(alias_name),
            canonical_key=canonical_key,
            canonical_name=_display(canonical_name),
        )
        db.add(row)
    else:
        row.alias_name = _display(alias_name)
        row.canonical_key = canonical_key
        row.canonical_name = _display(canonical_name)
    db.flush()
    return row


def delete_alias(db: Session, *, base_id: str, alias_key: str) -> bool:
    key = entity_key(alias_key)
    row = db.scalars(
        select(KnowledgeGraphAlias).where(
            KnowledgeGraphAlias.knowledge_base_id == base_id,
            KnowledgeGraphAlias.alias_key == key,
        )
    ).first()
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def _visible_document_ids(
    db: Session,
    base_id: str,
    principal: Principal | None,
) -> set[str] | None:
    allowed = (
        abac.member_sensitivity_limit(db, principal)
        if principal is not None
        else sensitivity.HIGHEST
    )
    if allowed == sensitivity.HIGHEST:
        return None
    return {
        row.id
        for row in db.execute(
            select(KnowledgeDocument.id, KnowledgeDocument.sensitivity).where(
                KnowledgeDocument.knowledge_base_id == base_id
            )
        ).all()
        if not sensitivity.exceeds(row.sensitivity, allowed)
    }


def _visible_entity_keys(
    db: Session,
    base_id: str,
    principal: Principal | None,
) -> set[str] | None:
    document_ids = _visible_document_ids(db, base_id, principal)
    if document_ids is None:
        return None
    if not document_ids:
        return set()
    return set(
        db.scalars(
            select(KnowledgeGraphEntity.name_key).where(
                KnowledgeGraphEntity.knowledge_base_id == base_id,
                KnowledgeGraphEntity.document_id.in_(document_ids),
            )
        ).all()
    )


def suggest_aliases(
    db: Session,
    *,
    base_id: str,
    name: str,
    limit: int = 8,
    include_vector: bool = True,
    principal: Principal | None = None,
) -> list[dict[str, object]]:
    """按字面相似度与可选向量相似度给出合并候选。"""
    query = _display(name)
    key = entity_key(name)
    if not key:
        return []
    rows = list(
        db.execute(
            select(
                KnowledgeGraphEntity.name_key,
                func.min(KnowledgeGraphEntity.name).label("name"),
                func.min(KnowledgeGraphEntity.type).label("type"),
                func.count(KnowledgeGraphEntity.id).label("mentions"),
            )
            .where(KnowledgeGraphEntity.knowledge_base_id == base_id)
            .group_by(KnowledgeGraphEntity.name_key)
        ).all()
    )
    visible = _visible_entity_keys(db, base_id, principal)
    if visible is not None:
        rows = [row for row in rows if row.name_key in visible]
    scored: dict[str, tuple[float, str, object]] = {}
    for row in rows:
        if row.name_key == key:
            continue
        ratio = SequenceMatcher(None, key, row.name_key).ratio()
        if key in row.name_key or row.name_key in key:
            ratio = max(ratio, 0.92)
        if ratio >= 0.5:
            scored[row.name_key] = (ratio, "lexical", row)
    if include_vector and rows:
        try:
            from app.services.knowledge_base.embeddings import cosine, get_embedding_provider

            candidates = rows[:200]
            provider = get_embedding_provider()
            vectors = provider.embed(
                [query, *[row.name or row.name_key for row in candidates]]
            )
            query_vector = vectors[0]
            for row, vector in zip(candidates, vectors[1:], strict=False):
                if row.name_key == key:
                    continue
                score = cosine(query_vector, vector)
                if score < 0.35:
                    continue
                existing = scored.get(row.name_key)
                if existing is None:
                    scored[row.name_key] = (score, "vector", row)
                else:
                    scored[row.name_key] = (
                        max(score, existing[0]),
                        "both",
                        row,
                    )
        except Exception:  # noqa: BLE001 - 向量候选失败不影响字面候选
            logger.warning("knowledge graph alias suggestion vector failed", exc_info=True)
    ordered = sorted(scored.items(), key=lambda item: (-item[1][0], item[0]))[: max(1, limit)]
    return [
        {
            "name": row.name or row.name_key,
            "name_key": row.name_key,
            "type": row.type or "other",
            "mentions": int(row.mentions),
            "score": round(score, 3),
            "reason": reason,
        }
        for _key, (score, reason, row) in ordered
    ]


def merge_preview(
    db: Session,
    *,
    base_id: str,
    alias_name: str,
    canonical_name: str,
    principal: Principal | None = None,
) -> dict[str, object]:
    """展示合并后会有多少提及/关系被归并，以及会产生的自环。"""
    alias_key = entity_key(alias_name)
    canonical_key = entity_key(canonical_name)
    aliases = resolve_map(db, base_id)
    final_canonical_key = canonical_key
    final_canonical_name = _display(canonical_name)
    if canonical_key in aliases:
        final_canonical_key, final_canonical_name = aliases[canonical_key]
    existing = aliases.get(alias_key)
    visible_ids = _visible_document_ids(db, base_id, principal)
    alias_entity_statement = select(func.count(KnowledgeGraphEntity.id)).where(
        KnowledgeGraphEntity.knowledge_base_id == base_id,
        KnowledgeGraphEntity.name_key == alias_key,
    )
    canonical_entity_statement = select(func.count(KnowledgeGraphEntity.id)).where(
        KnowledgeGraphEntity.knowledge_base_id == base_id,
        KnowledgeGraphEntity.name_key == final_canonical_key,
    )
    alias_relation_statement = select(func.count(KnowledgeGraphRelation.id)).where(
        KnowledgeGraphRelation.knowledge_base_id == base_id,
        or_(
            KnowledgeGraphRelation.source_key == alias_key,
            KnowledgeGraphRelation.target_key == alias_key,
        ),
    )
    self_loop_statement = select(func.count(KnowledgeGraphRelation.id)).where(
        KnowledgeGraphRelation.knowledge_base_id == base_id,
        or_(
            and_(
                KnowledgeGraphRelation.source_key == alias_key,
                KnowledgeGraphRelation.target_key == final_canonical_key,
            ),
            and_(
                KnowledgeGraphRelation.source_key == final_canonical_key,
                KnowledgeGraphRelation.target_key == alias_key,
            ),
        ),
    )
    entity_document_statement = select(KnowledgeGraphEntity.document_id).where(
        KnowledgeGraphEntity.knowledge_base_id == base_id,
        KnowledgeGraphEntity.name_key.in_([alias_key, final_canonical_key]),
    )
    relation_document_statement = select(KnowledgeGraphRelation.document_id).where(
        KnowledgeGraphRelation.knowledge_base_id == base_id,
        or_(
            KnowledgeGraphRelation.source_key == alias_key,
            KnowledgeGraphRelation.target_key == alias_key,
        ),
    )
    if visible_ids is not None:
        alias_entity_statement = alias_entity_statement.where(
            KnowledgeGraphEntity.document_id.in_(visible_ids)
        )
        canonical_entity_statement = canonical_entity_statement.where(
            KnowledgeGraphEntity.document_id.in_(visible_ids)
        )
        alias_relation_statement = alias_relation_statement.where(
            KnowledgeGraphRelation.document_id.in_(visible_ids)
        )
        self_loop_statement = self_loop_statement.where(
            KnowledgeGraphRelation.document_id.in_(visible_ids)
        )
        entity_document_statement = entity_document_statement.where(
            KnowledgeGraphEntity.document_id.in_(visible_ids)
        )
        relation_document_statement = relation_document_statement.where(
            KnowledgeGraphRelation.document_id.in_(visible_ids)
        )
    alias_mentions = db.scalar(alias_entity_statement) or 0
    canonical_mentions = db.scalar(canonical_entity_statement) or 0
    alias_relations = db.scalar(alias_relation_statement) or 0
    self_loops = db.scalar(self_loop_statement) or 0
    document_ids = set(db.scalars(entity_document_statement).all())
    document_ids.update(db.scalars(relation_document_statement).all())
    return {
        "alias_name": _display(alias_name),
        "canonical_name": final_canonical_name,
        "alias_key": alias_key,
        "canonical_key": final_canonical_key,
        "alias_mentions": int(alias_mentions),
        "canonical_mentions": int(canonical_mentions),
        "alias_relations": int(alias_relations),
        "self_loops": int(self_loops),
        "document_count": len(document_ids),
        "existing_alias": existing is not None,
        "existing_canonical_key": existing[0] if existing is not None else "",
        "would_create_cycle": alias_key == final_canonical_key,
    }
