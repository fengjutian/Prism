"""Transactional vector candidate index."""

from collections.abc import Iterable
from itertools import batched

from sqlalchemy import Select, case, delete, func, insert, select
from sqlalchemy.orm import Session

from app.core.tenancy import current_tenant
from app.models.entities import KnowledgeChunk, KnowledgeChunkVectorBucket
from app.services.knowledge_base.vector_buckets import adjacent_buckets, vector_bucket_keys


def index_vectors(db: Session, base_id: str, vectors: Iterable[tuple[str, list[float]]]) -> None:
    tenant_id = current_tenant()
    values = (
        {"chunk_id": chunk_id, "knowledge_base_id": base_id, "tenant_id": tenant_id, "bucket": bucket}
        for chunk_id, vector in vectors
        for bucket in vector_bucket_keys(vector)
    )
    for batch in batched(values, 1000):
        db.execute(insert(KnowledgeChunkVectorBucket), list(batch))


def delete_vector_buckets(
    db: Session, *, base_id: str, document_id: str | None = None, chunk_id: str | None = None
) -> None:
    buckets = KnowledgeChunkVectorBucket
    tenant_id = current_tenant()
    statement = delete(buckets).where(buckets.tenant_id == tenant_id, buckets.knowledge_base_id == base_id)
    if document_id is not None:
        statement = statement.where(
            buckets.chunk_id.in_(
                select(KnowledgeChunk.id).where(
                    KnowledgeChunk.document_id == document_id, KnowledgeChunk.tenant_id == tenant_id
                )
            )
        )
    if chunk_id is not None:
        statement = statement.where(buckets.chunk_id == chunk_id)
    db.execute(statement.execution_options(synchronize_session=False))


def vector_candidates(
    db: Session, statement: Select, base_id: str, keys: list[int], limit: int
) -> list[KnowledgeChunk]:
    if not keys:
        return []
    buckets = KnowledgeChunkVectorBucket
    ids = db.scalars(
        statement.with_only_columns(KnowledgeChunk.id)
        .join(buckets, buckets.chunk_id == KnowledgeChunk.id)
        .where(
            buckets.tenant_id == current_tenant(),
            buckets.knowledge_base_id == base_id,
            buckets.bucket.in_([*keys, *adjacent_buckets(keys)]),
        )
        .group_by(KnowledgeChunk.id)
        .order_by(func.sum(case((buckets.bucket.in_(keys), 2), else_=1)).desc(), KnowledgeChunk.id)
        .limit(limit)
    ).all()
    if not ids:
        return []
    rows = {chunk.id: chunk for chunk in db.scalars(statement.where(KnowledgeChunk.id.in_(ids)))}
    return [rows[chunk_id] for chunk_id in ids if chunk_id in rows]
