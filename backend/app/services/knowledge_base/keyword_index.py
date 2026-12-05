"""Transactional keyword postings shared by SQLite and PostgreSQL."""

from collections.abc import Sequence
from itertools import batched

from sqlalchemy import Select, delete, func, insert, select
from sqlalchemy.orm import Session

from app.core.tenancy import current_tenant
from app.models.entities import KnowledgeChunk, KnowledgeChunkTerm
from app.services.knowledge_base.hybrid import indexed_terms


def index_chunk_terms(db: Session, chunks: Sequence[KnowledgeChunk]) -> None:
    db.flush()
    values = (
        {
            "chunk_id": chunk.id,
            "knowledge_base_id": chunk.knowledge_base_id,
            "tenant_id": chunk.tenant_id,
            "term": term,
        }
        for chunk in chunks
        for term in indexed_terms(chunk.text)
    )
    for batch in batched(values, 1000):
        db.execute(insert(KnowledgeChunkTerm), list(batch))


def delete_document_terms(db: Session, document_id: str) -> None:
    tenant_id = current_tenant()
    chunk_ids = select(KnowledgeChunk.id).where(
        KnowledgeChunk.document_id == document_id, KnowledgeChunk.tenant_id == tenant_id
    )
    db.execute(
        delete(KnowledgeChunkTerm)
        .where(KnowledgeChunkTerm.tenant_id == tenant_id, KnowledgeChunkTerm.chunk_id.in_(chunk_ids))
        .execution_options(synchronize_session=False)
    )


def delete_chunk_terms(db: Session, chunk_id: str) -> None:
    db.execute(
        delete(KnowledgeChunkTerm).where(
            KnowledgeChunkTerm.tenant_id == current_tenant(), KnowledgeChunkTerm.chunk_id == chunk_id
        )
    )


def keyword_candidates(
    db: Session, statement: Select, base_id: str, terms: list[str], limit: int
) -> list[KnowledgeChunk]:
    if not terms:
        return []
    postings = KnowledgeChunkTerm
    matching_ids = db.scalars(
        statement.with_only_columns(KnowledgeChunk.id)
        .join(postings, postings.chunk_id == KnowledgeChunk.id)
        .where(
            postings.tenant_id == current_tenant(),
            postings.knowledge_base_id == base_id,
            postings.term.in_(terms),
        )
        .group_by(KnowledgeChunk.id)
        .order_by(func.count().desc(), KnowledgeChunk.id)
        .limit(limit)
    ).all()
    if not matching_ids:
        return []
    chunks = {row.id: row for row in db.scalars(statement.where(KnowledgeChunk.id.in_(matching_ids)))}
    return [chunks[chunk_id] for chunk_id in matching_ids if chunk_id in chunks]
