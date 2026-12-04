"""知识库：建库、导入文档、检索。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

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
    KnowledgeBaseCreate,
    KnowledgeBaseRead,
    KnowledgeBaseUpdate,
    KnowledgeDocumentCreate,
    KnowledgeDocumentRead,
    KnowledgeSearchHit,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    OcrStatusRead,
    Page,
)
from app.services.governance import abac
from app.services.audit.service import AuditService
from app.services.knowledge_base.index_jobs import list_jobs, requeue_document
from app.services.knowledge_base.knowledge import (
    add_document,
    delete_document,
    list_visible_bases,
    search_chunks,
)
from app.services.knowledge_base.ocr import ocr_status

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


@router.post(
    "/knowledge-bases",
    response_model=KnowledgeBaseRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_knowledge_base(
    payload: KnowledgeBaseCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = KnowledgeBase(
        name=payload.name,
        description=payload.description,
        allowed_agent_ids=payload.allowed_agent_ids,
        labels=payload.labels,
        owner_id=abac.owner_of(principal),
    )
    db.add(base)
    db.flush()
    AuditService(db).record(
        action="knowledge.create",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base.id}",
        decision="allow",
        reason="创建知识库",
        detail={"name": base.name},
    )
    db.commit()
    db.refresh(base)
    return base


@router.get("/knowledge-bases", response_model=Page[KnowledgeBaseRead], responses=_ERRORS)
def list_knowledge_bases(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    total = db.scalar(select(func.count()).select_from(KnowledgeBase)) or 0
    items = db.scalars(
        select(KnowledgeBase)
        .order_by(KnowledgeBase.created_at.desc(), KnowledgeBase.id)
        .limit(limit)
        .offset(offset)
    ).all()
    if abac.has_rules(db, resource_type="knowledge_base"):
        all_items = db.scalars(
            select(KnowledgeBase).order_by(KnowledgeBase.created_at.desc(), KnowledgeBase.id)
        ).all()
        allowed = abac.visible(
            db,
            principal,
            action="read",
            resource_type="knowledge_base",
            items=all_items,
        )
        total = len(allowed)
        items = allowed[offset : offset + limit]
    else:
        # 系统库（产物索引）装的是产物正文，不是用户上传的文档，
        # 不该占用户的知识库列表。检索照常——系统库里的文档照样能搜到。
        visible, visible_total = list_visible_bases(db, limit=limit, offset=offset)
        items = visible
        total = visible_total
    return Page[KnowledgeBaseRead](items=items, total=total, limit=limit, offset=offset)


@router.get("/knowledge-bases/{base_id}", response_model=KnowledgeBaseRead, responses=_ERRORS)
def get_knowledge_base(
    base_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="read", resource_type="knowledge_base", resource=base
    )
    return base


@router.patch("/knowledge-bases/{base_id}", response_model=KnowledgeBaseRead, responses=_ERRORS)
def update_knowledge_base(
    base_id: str,
    payload: KnowledgeBaseUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """改名称/描述，或调整读取门（哪些 Agent 能通过工具检索）。"""
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="write", resource_type="knowledge_base", resource=base
    )
    if payload.name is not None:
        base.name = payload.name
    if payload.description is not None:
        base.description = payload.description
    if payload.allowed_agent_ids is not None:
        base.allowed_agent_ids = payload.allowed_agent_ids
    if payload.labels is not None:
        base.labels = payload.labels
    AuditService(db).record(
        action="knowledge.update",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base.id}",
        decision="allow",
        reason="更新知识库",
        detail={"allowed_agents": len(base.allowed_agent_ids or [])},
    )
    db.commit()
    db.refresh(base)
    return base


@router.delete(
    "/knowledge-bases/{base_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS
)
def delete_knowledge_base(
    base_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="write", resource_type="knowledge_base", resource=base
    )
    AuditService(db).record(
        action="knowledge.delete",
        actor=principal_actor(principal),
        resource=f"knowledge_base:{base.id}",
        decision="allow",
        reason="删除知识库",
        detail={"name": base.name},
    )
    # 显式清理：SQLite 默认不强制外键，不能指望 ON DELETE CASCADE
    for document in db.scalars(
        select(KnowledgeDocument).where(KnowledgeDocument.knowledge_base_id == base.id)
    ).all():
        delete_document(db, document)
    db.delete(base)
    db.commit()
    return None


@router.post(
    "/knowledge-bases/{base_id}/documents",
    response_model=KnowledgeDocumentRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def upload_document(
    base_id: str,
    payload: KnowledgeDocumentCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="write", resource_type="knowledge_base", resource=base
    )
    document = add_document(db, knowledge_base=base, name=payload.name, content=payload.content)
    AuditService(db).record(
        action="knowledge.document.add",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document.id}",
        decision="allow",
        reason="导入文档并切块",
        detail={"knowledge_base_id": base.id, "chunk_count": document.chunk_count},
    )
    db.commit()
    db.refresh(document)
    return document



@router.get(
    "/knowledge-bases/{base_id}/documents",
    response_model=Page[KnowledgeDocumentRead],
    responses=_ERRORS,
)
def list_documents(
    base_id: str,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="read", resource_type="knowledge_base", resource=base
    )
    total = (
        db.scalar(
            select(func.count())
            .select_from(KnowledgeDocument)
            .where(KnowledgeDocument.knowledge_base_id == base_id)
        )
        or 0
    )
    items = db.scalars(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.knowledge_base_id == base_id)
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[KnowledgeDocumentRead](items=items, total=total, limit=limit, offset=offset)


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
    abac.enforce(
        db, principal, action="read", resource_type="knowledge_base", resource=base
    )
    items = list_jobs(db, base_id)
    total = len(items)
    return Page[IndexJobRead](
        items=items[offset : offset + limit],
        total=total,
        limit=limit,
        offset=offset,
    )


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

    上次失败的用同一份原件重试（用户可能刚装好 OCR 引擎）；
    已经成功的用现有文本重新切块。返回 202——任务还没跑完，
    状态看 `GET /knowledge-bases/{base_id}/index-jobs`。
    """
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="write", resource_type="knowledge_base", resource=base
    )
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
        detail={"knowledge_base_id": base_id, "index_job_id": job.id},
    )
    db.commit()
    db.refresh(job)
    return job


@router.post(
    "/knowledge-bases/{base_id}/search",
    response_model=KnowledgeSearchResponse,
    responses=_ERRORS,
)
def search(
    base_id: str,
    payload: KnowledgeSearchRequest,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="read", resource_type="knowledge_base", resource=base
    )
    hits = search_chunks(
        db,
        knowledge_base_id=base_id,
        query=payload.query,
        limit=min(payload.limit, settings.knowledge_top_k * 4),
    )
    return KnowledgeSearchResponse(
        hits=[KnowledgeSearchHit(**hit.to_dict()) for hit in hits],
        count=len(hits),
    )
