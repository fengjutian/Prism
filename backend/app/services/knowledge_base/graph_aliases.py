"""知识图谱实体别名规则。

别名只影响「读到时先归并成哪个规范实体」：新抽取落库前会解析别名，已有图谱
在规则变化后会排队重建；查询阶段也会把提问里的别名扩展到规范实体和别名键，
避免重建完成前完全搜不到。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.knowledge import KnowledgeGraphAlias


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
