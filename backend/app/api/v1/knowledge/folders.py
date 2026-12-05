"""知识库文件夹：列目录、建文件夹、移动文档、本地目录同步条目。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy import func, select, union
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.knowledge.common import _ERRORS
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase, KnowledgeDocument, KnowledgeFolder
from app.schemas.dto import (
    KnowledgeDocumentRead,
    KnowledgeFolderPath,
    KnowledgeFolderRead,
    KnowledgeFolderSyncEntry,
    Page,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base.folders import ensure_knowledge_folder, validate_folder_path
from app.services.knowledge_base.index_jobs import JOB_PENDING
from app.services.knowledge_base.knowledge import delete_document, lock_knowledge_base

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


@router.get(
    "/knowledge-bases/{base_id}/folders",
    response_model=list[KnowledgeFolderRead],
    responses=_ERRORS,
)
def list_folders(
    base_id: str,
    folder: str = Query("", max_length=1024),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="read", resource_type="knowledge_base", resource=base)
    folder = validate_folder_path(folder)
    prefix = f"{folder}/" if folder else ""
    column = KnowledgeDocument.folder_path
    document_paths = select(column).where(
        KnowledgeDocument.knowledge_base_id == base.id,
        column != "",
        column.startswith(prefix, autoescape=True),
    )
    explicit_paths = select(KnowledgeFolder.path).where(
        KnowledgeFolder.knowledge_base_id == base.id,
        KnowledgeFolder.path.startswith(prefix, autoescape=True),
    )
    paths = db.scalars(union(document_paths, explicit_paths))
    children = sorted(
        {
            path[len(prefix) :].partition("/")[0]
            for path in paths
            if len(path) > len(prefix) and path.startswith(prefix)
        }
    )
    return [KnowledgeFolderRead(name=name, path=prefix + name) for name in children]


@router.get(
    "/knowledge-bases/{base_id}/folder-sync/{source_key}",
    response_model=Page[KnowledgeFolderSyncEntry],
    responses=_ERRORS,
)
def list_folder_sync_entries(
    base_id: str,
    source_key: str = Path(pattern=r"^[0-9a-f]{64}$"),
    limit: int = Query(200, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    conditions = (
        KnowledgeDocument.knowledge_base_id == base_id,
        KnowledgeDocument.sync_source_key == source_key,
        KnowledgeDocument.sync_relative_path.is_not(None),
    )
    total = db.scalar(select(func.count()).select_from(KnowledgeDocument).where(*conditions)) or 0
    items = db.scalars(
        select(KnowledgeDocument)
        .where(*conditions)
        .order_by(KnowledgeDocument.sync_relative_path, KnowledgeDocument.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return Page[KnowledgeFolderSyncEntry](
        items=[KnowledgeFolderSyncEntry.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/knowledge-bases/{base_id}/folder-sync/{source_key}/files/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def remove_folder_sync_document(
    base_id: str,
    document_id: str,
    source_key: str = Path(pattern=r"^[0-9a-f]{64}$"),
    digest: str = Query(pattern=r"^(?:[0-9a-f]{64})?$"),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    lock_knowledge_base(db, base_id)
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id,
            KnowledgeDocument.knowledge_base_id == base_id,
            KnowledgeDocument.sync_source_key == source_key,
        )
    )
    if document is None:
        raise AppError(ErrorCode.NOT_FOUND, "Folder sync document not found", status_code=404)
    if document.sync_digest != digest or JOB_PENDING in (document.index_status, document.update_status):
        raise AppError(ErrorCode.CONFLICT, "同步文档已变化或正在索引，请重新预览", status_code=409)
    delete_document(db, document)
    AuditService(db).record(
        action="knowledge.folder_sync.remove",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document_id}",
        decision="allow",
        reason="移除本地目录已不存在的同步文档",
        detail={"knowledge_base_id": base_id},
    )
    db.commit()
    return None


@router.post(
    "/knowledge-bases/{base_id}/folders",
    response_model=KnowledgeFolderRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_folder(
    base_id: str,
    payload: KnowledgeFolderPath,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    path = validate_folder_path(payload.folder_path)
    if not path:
        raise AppError(ErrorCode.VALIDATION_ERROR, "请填写新的文件夹路径", status_code=422)
    lock_knowledge_base(db, base.id)
    if ensure_knowledge_folder(db, base.id, path):
        AuditService(db).record(
            action="knowledge.folder.create",
            actor=principal_actor(principal),
            resource=f"knowledge_base:{base.id}",
            decision="allow",
            reason="创建知识库文件夹",
            detail={"folder_path": path},
        )
    db.commit()
    return KnowledgeFolderRead(name=path.rsplit("/", 1)[-1], path=path)


@router.patch(
    "/knowledge-bases/{base_id}/documents/{document_id}/folder",
    response_model=KnowledgeDocumentRead,
    responses=_ERRORS,
)
def move_document(
    base_id: str,
    document_id: str,
    payload: KnowledgeFolderPath,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    path = validate_folder_path(payload.folder_path)
    lock_knowledge_base(db, base.id)
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != base.id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)
    if document.folder_path != path:
        previous = document.folder_path
        ensure_knowledge_folder(db, base.id, previous)
        ensure_knowledge_folder(db, base.id, path)
        document.folder_path = path
        AuditService(db).record(
            action="knowledge.document.move",
            actor=principal_actor(principal),
            resource=f"knowledge_document:{document.id}",
            decision="allow",
            reason="移动知识库文档",
            detail={"from_folder": previous, "to_folder": path},
        )
    db.commit()
    return document
