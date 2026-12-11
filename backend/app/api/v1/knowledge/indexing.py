"""知识库的 OCR、索引任务与搜索接口。"""

from __future__ import annotations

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
    KnowledgeSearchDiagnostics,
    KnowledgeSearchHit,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    OcrStatusRead,
    Page,
)
from app.schemas.knowledge import DocumentReindexRead
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base.index_jobs import list_jobs, requeue_document
from app.services.knowledge_base.knowledge import (
    rebuild_base_embeddings,
    search_chunks,
)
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
    return OcrStatusRead(**ocr_status())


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
    items = list_jobs(db, base_id)
    total = len(items)
    return Page[IndexJobRead](
        items=items[offset : offset + limit],
        total=total,
        limit=limit,
        offset=offset,
    )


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
    response_model=DocumentReindexRead,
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
    input_source = "original_file" if job.source_path else "existing_text"
    AuditService(db).record(
        action="knowledge.document.reindex",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document_id}",
        decision="allow",
        reason="重新排队索引",
        detail={"knowledge_base_id": base_id, "index_job_id": job.id, "input_source": input_source},
    )
    result = DocumentReindexRead(
        **IndexJobRead.model_validate(job).model_dump(),
        input_source=input_source,
    )
    db.commit()
    return result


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
    diagnostics = {} if payload.include_diagnostics else None
    hits = search_chunks(
        db,
        knowledge_base_id=base_id,
        query=payload.query,
        limit=min(payload.limit, settings.knowledge_top_k * 4),
        diagnostics=diagnostics,
        category=payload.filters.category if payload.filters else "",
        source=payload.filters.source if payload.filters else "",
    )
    return KnowledgeSearchResponse(
        hits=[KnowledgeSearchHit(document_id=hit.document_id, **hit.to_dict()) for hit in hits],
        count=len(hits),
        diagnostics=KnowledgeSearchDiagnostics.model_validate(diagnostics) if diagnostics else None,
    )
