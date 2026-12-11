"""知识库文档的片段读取与修正、文档删除。

从 ``documents.py`` 拆出来：端点模块超过 400 行会被平台契约测试拦下。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase, KnowledgeChunk, KnowledgeDocument
from app.schemas.dto import (
    ErrorEnvelope,
    KnowledgeChunkCorrection,
    KnowledgeChunkRead,
    KnowledgePassage,
    Page,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base.knowledge import correct_document_chunk, delete_document

from .documents import get_document

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "冲突"},
    422: {"model": ErrorEnvelope, "description": "参数不合法"},
}

router = APIRouter(prefix="/api/v1", tags=["knowledge"])


@router.get(
    "/knowledge-bases/{base_id}/documents/{document_id}/passages/{seq}",
    response_model=list[KnowledgePassage],
    response_model_exclude_none=True,
    responses=_ERRORS,
)
def get_passage_context(
    base_id: str,
    document_id: str,
    seq: int,
    chunk_id: str | None = Query(None, max_length=64),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    document = get_document(base_id, document_id, principal, db)
    passages = list(
        db.scalars(
            select(KnowledgeChunk)
            .where(
                KnowledgeChunk.knowledge_base_id == base_id,
                KnowledgeChunk.document_id == document.id,
                KnowledgeChunk.seq.between(seq - 1, seq + 1),
            )
            .order_by(KnowledgeChunk.seq)
        )
    )
    if not any(passage.seq == seq and (chunk_id is None or passage.id == chunk_id) for passage in passages):
        raise AppError(ErrorCode.NOT_FOUND, "Passage not found", status_code=404)
    return passages


@router.get(
    "/knowledge-bases/{base_id}/documents/{document_id}/chunks",
    response_model=Page[KnowledgeChunkRead],
    responses=_ERRORS,
)
def list_document_chunks(
    base_id: str,
    document_id: str,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    document = get_document(base_id, document_id, principal, db)
    chunks = list(
        db.scalars(
            select(KnowledgeChunk)
            .where(KnowledgeChunk.knowledge_base_id == base_id, KnowledgeChunk.document_id == document.id)
            .order_by(KnowledgeChunk.seq, KnowledgeChunk.id)
            .offset(offset)
            .limit(limit)
        )
    )
    return Page[KnowledgeChunkRead](
        items=[KnowledgeChunkRead.model_validate(chunk) for chunk in chunks],
        total=document.chunk_count,
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/knowledge-bases/{base_id}/documents/{document_id}/chunks/{chunk_id}",
    response_model=KnowledgeChunkRead,
    responses=_ERRORS,
)
def correct_chunk(
    base_id: str,
    document_id: str,
    chunk_id: str,
    payload: KnowledgeChunkCorrection,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    chunk = correct_document_chunk(
        db,
        base_id=base_id,
        document_id=document_id,
        chunk_id=chunk_id,
        text=payload.text,
    )
    if chunk.id != chunk_id:
        AuditService(db).record(
            action="knowledge.document.chunk.correct",
            actor=principal_actor(principal),
            resource=f"knowledge_document:{document_id}",
            decision="allow",
            reason="修正知识库片段",
            detail={"old_chunk_id": chunk_id, "chunk_id": chunk.id, "seq": chunk.seq},
        )
    db.commit()
    return chunk


@router.delete(
    "/knowledge-bases/{base_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def remove_document(
    base_id: str,
    document_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = get_or_404(db, KnowledgeDocument, document_id, "Document")
    if document.knowledge_base_id != base_id:
        get_or_404(db, KnowledgeDocument, "missing", "Document")
    if document.update_status == "pending":
        raise AppError(ErrorCode.CONFLICT, "文档正在更新，请在索引完成后删除", status_code=409)
    delete_document(db, document)
    AuditService(db).record(
        action="knowledge.document.delete",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document_id}",
        decision="allow",
        reason="删除文档",
        detail={"knowledge_base_id": base_id},
    )
    db.commit()
    return None
