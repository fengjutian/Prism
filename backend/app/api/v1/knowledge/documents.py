"""知识库文档：详情、正文编辑、元数据、原件、片段与删除。

知识库本身的增删改查留在 `knowledge.py`；文件夹与同步留在 `folders.py`。
"""

from __future__ import annotations

from hashlib import sha256

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.knowledge.common import _ERRORS
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import IndexJob, KnowledgeBase, KnowledgeChunk, KnowledgeDocument
from app.schemas.dto import (
    IndexJobRead,
    KnowledgeChunkCorrection,
    KnowledgeChunkRead,
    KnowledgeDocumentMetadataUpdate,
    KnowledgeDocumentRead,
    KnowledgeDocumentRename,
    KnowledgeDocumentTextRead,
    KnowledgeDocumentTextUpdate,
    KnowledgePassage,
    Page,
)
from app.services.audit.service import AuditService
from app.services.governance import abac, sensitivity
from app.services.knowledge_base.index_jobs import (
    JOB_FAILED,
    JOB_PENDING,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    begin_document_update,
    busy_document,
    enqueue_index_job,
    latest_job_for_document,
    resolve_source,
)
from app.services.knowledge_base.knowledge import correct_document_chunk, delete_document

_ORIGINAL_PREVIEW_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".bmp": "image/bmp",
}

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


@router.get(
    "/knowledge-bases/{base_id}/documents/{document_id}",
    response_model=KnowledgeDocumentRead,
    responses=_ERRORS,
)
def get_document(
    base_id: str,
    document_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="read", resource_type="knowledge_base", resource=base
    )
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != base_id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)
    return document


def _text_document(db: Session, principal: Principal, base_id: str, document_id: str) -> KnowledgeDocument:
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != base.id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)
    if base.is_system or not document.editable_text:
        raise AppError(ErrorCode.CONFLICT, "此文档不支持在线编辑正文", status_code=409)
    return document


def _text_revision(content: str) -> str:
    return sha256(content.encode()).hexdigest()


@router.get(
    "/knowledge-bases/{base_id}/documents/{document_id}/text",
    response_model=KnowledgeDocumentTextRead,
    responses=_ERRORS,
)
def read_document_text(
    base_id: str,
    document_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    document = _text_document(db, principal, base_id, document_id)
    latest = latest_job_for_document(db, document.id)
    return KnowledgeDocumentTextRead(
        content=document.content,
        revision=_text_revision(document.content),
        draft_content=latest.pending_text if latest is not None and latest.status == JOB_FAILED else None,
    )


@router.put(
    "/knowledge-bases/{base_id}/documents/{document_id}/text",
    response_model=IndexJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
def queue_document_text_update(
    base_id: str,
    document_id: str,
    payload: KnowledgeDocumentTextUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    document = _text_document(db, principal, base_id, document_id)
    if not payload.content.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "文档正文不能为空", status_code=422)
    begin_document_update(db, document)
    db.refresh(document)
    if not document.editable_text or _text_revision(document.content) != payload.revision:
        raise AppError(ErrorCode.CONFLICT, "文档正文已变化，请重新打开编辑器", status_code=409)
    if document.content == payload.content:
        raise AppError(ErrorCode.VALIDATION_ERROR, "文档正文没有变化", status_code=422)
    previous = latest_job_for_document(db, document.id)
    if previous is not None:
        if previous.status in {JOB_PENDING, JOB_RUNNING}:
            raise busy_document()
        if previous.status == JOB_FAILED:
            previous.pending_text = None
            previous.source_path = ""
    job = enqueue_index_job(
        db, document=document, filename=document.name, pending_text=payload.content,
    )
    AuditService(db).record(
        action="knowledge.document.text.update",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document.id}",
        decision="allow",
        reason="提交正文更新",
        detail={"knowledge_base_id": base_id, "index_job_id": job.id},
    )
    db.commit()
    db.refresh(job)
    return job


@router.patch(
    "/knowledge-bases/{base_id}/documents/{document_id}/metadata",
    response_model=KnowledgeDocumentRead,
    responses=_ERRORS,
)
def update_document_metadata(
    base_id: str,
    document_id: str,
    payload: KnowledgeDocumentMetadataUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != base.id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)
    fields = payload.model_dump(exclude_unset=True)
    level = fields.pop("sensitivity", None)
    for field, value in fields.items():
        if value is None:
            continue
        setattr(document, field, value.strip())
    if level is not None and level != document.sensitivity:
        # 级别变更单独留痕：`sensitivity.downgrade` 能回答「谁把机密降成了公开」。
        sensitivity.record_change(
            db,
            resource_type="knowledge_document",
            resource_id=document.id,
            old=document.sensitivity,
            new=level,
        )
        document.sensitivity = level
        document.sensitivity_source = "manual"
        fields["sensitivity"] = level
    if fields:
        AuditService(db).record(
            action="knowledge.document.metadata.update",
            actor=principal_actor(principal),
            resource=f"knowledge_document:{document.id}",
            decision="allow",
            reason="更新文档元数据",
            detail={"fields": sorted(fields)},
        )
    db.commit()
    return document


@router.patch(
    "/knowledge-bases/{base_id}/documents/{document_id}/name",
    response_model=KnowledgeDocumentRead,
    responses=_ERRORS,
)
def rename_document(
    base_id: str,
    document_id: str,
    payload: KnowledgeDocumentRename,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != base.id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)
    if any(char in payload.name for char in "/\\") or any(ord(char) < 32 for char in payload.name):
        raise AppError(ErrorCode.VALIDATION_ERROR, "文档名称不能包含路径分隔符或控制字符", status_code=422)
    if document.name != payload.name:
        document.name = payload.name
        AuditService(db).record(
            action="knowledge.document.rename",
            actor=principal_actor(principal),
            resource=f"knowledge_document:{document.id}",
            decision="allow",
            reason="重命名知识库文档",
            detail={"knowledge_base_id": base.id},
        )
    db.commit()
    return document


@router.get("/knowledge-bases/{base_id}/documents/{document_id}/original", responses=_ERRORS)
def download_original(
    base_id: str,
    document_id: str,
    preview: bool = Query(False),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    document = get_document(base_id, document_id, principal, db)
    # 数据分级（V0.5）：原件下载走与产物相同的闸门——L4 默认禁止下载，
    # L3 起留审计；`?preview=1` 是平台内受控查看，不受此限。
    level = sensitivity.effective(document.sensitivity)
    if not preview:
        level = sensitivity.guard_download(
            db,
            resource_type="knowledge_document",
            resource_id=document.id,
            level=document.sensitivity,
            what="知识库文档",
        )
    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Content-Sensitivity": level,
    }
    job = db.scalars(
        select(IndexJob).where(
            IndexJob.knowledge_base_id == base_id,
            IndexJob.document_id == document.id,
            IndexJob.status == JOB_SUCCEEDED,
            IndexJob.source_path != "",
        ).order_by(IndexJob.finished_at.desc()).limit(1)
    ).first()
    if job is not None:
        try:
            path = resolve_source(job.source_path)
        except ValueError:
            path = None
        if path is not None and path.is_file():
            return FileResponse(
                path,
                filename=job.filename,
                media_type=(
                    _ORIGINAL_PREVIEW_TYPES.get(path.suffix.lower(), "application/octet-stream")
                    if preview else "application/octet-stream"
                ),
                headers=headers,
            )
    raise AppError(ErrorCode.NOT_FOUND, "Knowledge document original not available", status_code=404)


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
    passages = list(db.scalars(select(KnowledgeChunk).where(
        KnowledgeChunk.knowledge_base_id == base_id,
        KnowledgeChunk.document_id == document.id,
        KnowledgeChunk.seq.between(seq - 1, seq + 1),
    ).order_by(KnowledgeChunk.seq)))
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
    chunks = list(db.scalars(
        select(KnowledgeChunk).where(
            KnowledgeChunk.knowledge_base_id == base_id, KnowledgeChunk.document_id == document.id
        ).order_by(KnowledgeChunk.seq, KnowledgeChunk.id).offset(offset).limit(limit)
    ))
    return Page[KnowledgeChunkRead](
        items=[KnowledgeChunkRead.model_validate(chunk) for chunk in chunks],
        total=document.chunk_count, limit=limit, offset=offset,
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
        db, base_id=base_id, document_id=document_id, chunk_id=chunk_id, text=payload.text,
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
    abac.enforce(
        db, principal, action="write", resource_type="knowledge_base", resource=base
    )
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
