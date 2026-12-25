"""知识库的 OCR、索引任务与搜索接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.schemas.dto import (
    ErrorEnvelope,
    IndexJobRead,
    KnowledgeChunkPreviewRequest,
    KnowledgePassage,
    KnowledgeSearchDiagnostics,
    KnowledgeSearchHit,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    OcrStatusRead,
    Page,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base.chunking import chunk_document
from app.services.knowledge_base.embeddings import get_embedding_provider
from app.services.knowledge_base.index_jobs import list_jobs, requeue_document
from app.services.knowledge_base.knowledge import (
    effective_chunk_settings,
    rebuild_base_embeddings,
    search_chunks,
)
from app.services.knowledge_base.managed_bridge import interleave_hits, managed_hits, workspace
from app.services.knowledge_base.ocr import ocr_status

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


@router.get("/knowledge-ocr-status", response_model=OcrStatusRead, responses=_ERRORS)
def get_ocr_status(
    _principal: Principal = Depends(require_permission(READ)),
):
    """当前 OCR 引擎状态。

    前端用它决定「扫描件能不能救」：引擎不可用时，后台任务会带着
    「怎么装」的提示失败——与其让用户白等一次，不如提前告诉他。
    """
    return OcrStatusRead.model_validate(ocr_status())


@router.get(
    "/knowledge-bases/{base_id}/index-jobs",
    response_model=Page[IndexJobRead],
    responses=_ERRORS,
)
def list_index_jobs(
    base_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """知识库下的索引任务，新的在前。"""
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="read", resource_type="knowledge_base", resource=base)
    items, total = list_jobs(db, base_id, limit=limit, offset=offset)
    return Page[IndexJobRead](
        items=[IndexJobRead.model_validate(item, from_attributes=True) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/knowledge-bases/{base_id}/managed-index", responses=_ERRORS)
def managed_versions(
    base_id: str, principal: Principal = Depends(require_permission(WRITE_AGENTS)), db: Session = Depends(get_db)
) -> list[dict[str, int | str | bool]]:
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    if base.is_system or base_id not in settings.knowledge_workspaces.get(principal.tenant_id, {}):
        return []
    with workspace(base_id, principal) as store:
        return [
            {"generation": g, "model": m, "active": g == active}
            for g, m, active in store.db.execute(
                "SELECT generation,model,active FROM generations CROSS JOIN scope ORDER BY generation DESC"
            )
        ]


@router.post("/knowledge-bases/{base_id}/managed-index/{generation}", responses=_ERRORS)
def activate_managed_version(
    base_id: str,
    generation: int,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    if base.is_system:
        raise AppError(ErrorCode.NOT_FOUND, "No bound index", status_code=404)
    with workspace(base_id, principal) as store:
        provider = get_embedding_provider()
        row = store.db.execute(
            "SELECT model,dimension FROM generations WHERE generation=?", (generation,)
        ).fetchone()
        if not row or row != (provider.name, provider.dimension):
            raise AppError(ErrorCode.CONFLICT, "Missing generation or incompatible embedding", status_code=409)
        store.activate(generation)
    AuditService(db).record(
        action="knowledge.index.activate",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base_id}",
        decision="allow",
        reason="Activate managed index",
        detail={"generation": generation},
    )
    db.commit()
    return {"generation": generation}


@router.post("/knowledge-bases/{base_id}/reindex", responses=_ERRORS)
def reindex_base(
    base_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
) -> dict[str, str | int]:
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    result = rebuild_base_embeddings(db, base)
    AuditService(db).record(
        action="knowledge.reindex",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base_id}",
        decision="allow",
        reason="整库重建向量",
        detail=result,
    )
    db.commit()
    return result


@router.post(
    "/knowledge-bases/{base_id}/documents/{document_id}/reindex",
    response_model=IndexJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
def reindex_document(
    base_id: str,
    document_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """重新排队索引。

    返回 202 和任务预定使用的输入。任务状态可通过索引任务列表查询。
    """
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = get_or_404(db, KnowledgeDocument, document_id, "Document")
    if document.knowledge_base_id != base_id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)

    job = requeue_document(db, document)
    AuditService(db).record(
        action="knowledge.document.reindex",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document_id}",
        decision="allow",
        reason="重新排队索引",
        detail={"knowledge_base_id": base_id, "index_job_id": job.id, "input_source": job.input_source},
    )
    result = IndexJobRead.model_validate(job)
    db.commit()
    return result


@router.post(
    "/knowledge-bases/{base_id}/chunk-preview",
    response_model=list[KnowledgePassage],
    responses=_ERRORS,
)
def preview_document_chunks(
    base_id: str,
    payload: KnowledgeChunkPreviewRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """用当前库级切块配置预览切块结果（只计算，不写库）。"""
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="read", resource_type="knowledge_base", resource=base)
    size, overlap = effective_chunk_settings(base)
    groups = chunk_document(payload.content, size=size, overlap=overlap)
    items: list[KnowledgePassage] = []
    for parent_seq, group in enumerate(groups):
        for piece in group.chunks:
            items.append(
                KnowledgePassage(
                    seq=len(items),
                    text=piece.text,
                    section=group.section,
                    parent_seq=parent_seq,
                )
            )
    if not items:
        raise AppError(ErrorCode.VALIDATION_ERROR, "内容为空，无法切块", status_code=422)
    return items


@router.post(
    "/knowledge-bases/{base_id}/search",
    response_model=KnowledgeSearchResponse,
    response_model_exclude_none=True,
    responses=_ERRORS,
)
def search(
    base_id: str,
    payload: KnowledgeSearchRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="read", resource_type="knowledge_base", resource=base)
    diagnostics: dict[str, Any] | None = {} if payload.include_diagnostics else None
    hits = search_chunks(
        db,
        knowledge_base_id=base_id,
        query=payload.query,
        limit=min(payload.limit, settings.knowledge_top_k * 4),
        diagnostics=diagnostics,
        category=payload.filters.category if payload.filters else "",
        source=payload.filters.source if payload.filters else "",
        tags=tuple(payload.filters.tags) if payload.filters else (),
        name_contains=payload.filters.name_contains if payload.filters else "",
    )
    if not base.is_system and (not payload.filters or not any(payload.filters.model_dump().values())):
        cap = min(payload.limit, settings.knowledge_top_k * 4, 20)
        hits = interleave_hits(hits, managed_hits(base_id, principal, payload.query, cap), cap)
    return KnowledgeSearchResponse(
        hits=[KnowledgeSearchHit(document_id=hit.document_id, **hit.to_dict()) for hit in hits],
        count=len(hits),
        diagnostics=KnowledgeSearchDiagnostics.model_validate(diagnostics) if diagnostics else None,
    )
