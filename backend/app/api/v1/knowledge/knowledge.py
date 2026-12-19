"""知识库：建库、列表、导入文档、文档列表。

文档详情/正文/片段在 `documents.py`，文件夹与同步在 `folders.py`，
三块共用 `common.py` 的分页常量与错误契约。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.knowledge.common import _ERRORS, DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase, KnowledgeDocument, KnowledgeFolder
from app.schemas.dto import (
    KnowledgeBaseCreate,
    KnowledgeBaseRead,
    KnowledgeBaseUpdate,
    KnowledgeDocumentCounts,
    KnowledgeDocumentCreate,
    KnowledgeDocumentRead,
    Page,
    as_read,
)
from app.services.audit.service import AuditService
from app.services.governance import abac, sensitivity
from app.services.knowledge_base import graph
from app.services.knowledge_base.folders import validate_folder_path
from app.services.knowledge_base.knowledge import (
    add_document,
    delete_document,
    list_visible_bases,
    lock_knowledge_base,
)

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


def _base_reads(db: Session, bases: list[KnowledgeBase]) -> list[KnowledgeBaseRead]:
    counts = {base.id: KnowledgeDocumentCounts() for base in bases}
    if not counts:
        return []
    rows = db.execute(
        select(
            KnowledgeDocument.knowledge_base_id,
            KnowledgeDocument.index_status,
            KnowledgeDocument.update_status,
            func.count(),
        )
        .where(KnowledgeDocument.knowledge_base_id.in_(counts))
        .group_by(
            KnowledgeDocument.knowledge_base_id,
            KnowledgeDocument.index_status,
            KnowledgeDocument.update_status,
        )
    )
    for base_id, state, update_state, total in rows:
        item = counts[base_id]
        item.total += total
        if state in {"ready", "pending", "failed"}:
            setattr(item, state, getattr(item, state) + total)
        if update_state == "pending":
            item.updating += total
        elif update_state == "failed":
            item.update_failed += total
    return [
        KnowledgeBaseRead.model_validate(base).model_copy(update={"document_counts": counts[base.id]})
        for base in bases
    ]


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
        sensitivity=payload.sensitivity,
        owner_id=abac.owner_of(principal),
        chunk_size=payload.chunk_size,
        chunk_overlap=payload.chunk_overlap,
        keep_originals=payload.keep_originals,
        auto_retrieve=payload.auto_retrieve,
        full_text_max_chars=payload.full_text_max_chars,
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
    # 分级开启时也要走全量过滤：级别是逐行的，先分页再过滤会让
    # 「第 2 页全是 L3」这种结果漏出去，total 也会虚高。
    if sensitivity.enabled() or abac.has_rules(db, resource_type="knowledge_base"):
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
    return Page[KnowledgeBaseRead](items=_base_reads(db, list(items)), total=total, limit=limit, offset=offset)


@router.get("/knowledge-bases/{base_id}", response_model=KnowledgeBaseRead, responses=_ERRORS)
def get_knowledge_base(
    base_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="read", resource_type="knowledge_base", resource=base)
    return _base_reads(db, [base])[0]


@router.patch("/knowledge-bases/{base_id}", response_model=KnowledgeBaseRead, responses=_ERRORS)
def update_knowledge_base(
    base_id: str,
    payload: KnowledgeBaseUpdate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """改名称/描述，或调整读取门（哪些 Agent 能通过工具检索）。"""
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    if payload.name is not None:
        base.name = payload.name
    if payload.description is not None:
        base.description = payload.description
    if payload.allowed_agent_ids is not None:
        base.allowed_agent_ids = payload.allowed_agent_ids
    if payload.labels is not None:
        base.labels = payload.labels
    if "chunk_size" in payload.model_fields_set:
        base.chunk_size = payload.chunk_size
    if "chunk_overlap" in payload.model_fields_set:
        base.chunk_overlap = payload.chunk_overlap
    if "keep_originals" in payload.model_fields_set:
        base.keep_originals = payload.keep_originals
    if payload.auto_retrieve is not None:
        base.auto_retrieve = payload.auto_retrieve
    if payload.full_text_max_chars is not None:
        base.full_text_max_chars = payload.full_text_max_chars
    if payload.sensitivity is not None and payload.sensitivity != base.sensitivity:
        # 降级需要写策略权限（WRITE_POLICY 由路由层保证），并且单独留一条审计：
        # 「谁把机密降成公开」是这套机制最该被追问的动作。
        sensitivity.record_change(
            db,
            resource_type="knowledge_base",
            resource_id=base.id,
            old=base.sensitivity,
            new=payload.sensitivity,
        )
        base.sensitivity = payload.sensitivity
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
    return _base_reads(db, [base])[0]


@router.delete("/knowledge-bases/{base_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS)
def delete_knowledge_base(
    base_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    lock_knowledge_base(db, base.id)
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
    db.execute(delete(KnowledgeFolder).where(KnowledgeFolder.knowledge_base_id == base.id))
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
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = add_document(
        db,
        knowledge_base=base,
        name=payload.name,
        content=payload.content,
        folder_path=validate_folder_path(payload.folder_path),
        sensitivity_level=payload.sensitivity,
    )
    AuditService(db).record(
        action="knowledge.document.add",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document.id}",
        decision="allow",
        reason="导入文档并切块",
        detail={"knowledge_base_id": base.id, "chunk_count": document.chunk_count},
    )
    graph.schedule_rebuild_if_present(db, base.id)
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
    failed_only: bool = False,
    folder: str | None = Query(None, max_length=1024),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="read", resource_type="knowledge_base", resource=base)
    conditions = [KnowledgeDocument.knowledge_base_id == base_id]
    if folder is not None:
        conditions.append(KnowledgeDocument.folder_path == validate_folder_path(folder))
    if failed_only:
        conditions.append(
            or_(
                KnowledgeDocument.index_status == "failed",
                KnowledgeDocument.update_status == "failed",
            )
        )
    total = db.scalar(select(func.count()).select_from(KnowledgeDocument).where(*conditions)) or 0
    items = db.scalars(
        select(KnowledgeDocument)
        .where(*conditions)
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[KnowledgeDocumentRead](
        items=as_read(KnowledgeDocumentRead, items), total=total, limit=limit, offset=offset
    )
