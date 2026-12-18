"""知识库之间移动文档与文件夹。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.knowledge.common import _ERRORS
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.schemas.knowledge import (
    KnowledgeDocumentMove,
    KnowledgeDocumentRead,
    KnowledgeFolderMove,
    KnowledgeFolderMoveResult,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base.move import move_document_to_base, move_folder_to_base

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


def _writable_base(db: Session, principal: Principal, base_id: str) -> KnowledgeBase:
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    return base


@router.post(
    "/knowledge-bases/{base_id}/documents/{document_id}/move",
    response_model=KnowledgeDocumentRead,
    responses=_ERRORS,
)
def move_document(
    base_id: str,
    document_id: str,
    payload: KnowledgeDocumentMove,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    source = _writable_base(db, principal, base_id)
    target = _writable_base(db, principal, payload.target_base_id)
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != source.id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)

    old_base_id = document.knowledge_base_id
    old_folder = document.folder_path
    document = move_document_to_base(
        db,
        source_base_id=source.id,
        target_base_id=target.id,
        document_id=document.id,
        folder_path=payload.folder_path,
    )
    if old_base_id != document.knowledge_base_id or old_folder != document.folder_path:
        AuditService(db).record(
            action="knowledge.document.move",
            actor=principal_actor(principal),
            resource=f"knowledge_document:{document.id}",
            decision="allow",
            reason="移动知识库文档",
            detail={
                "from_base_id": old_base_id,
                "to_base_id": document.knowledge_base_id,
                "from_folder": old_folder,
                "to_folder": document.folder_path,
            },
        )
    db.commit()
    return document


@router.post(
    "/knowledge-bases/{base_id}/folders/move",
    response_model=KnowledgeFolderMoveResult,
    responses=_ERRORS,
)
def move_folder(
    base_id: str,
    payload: KnowledgeFolderMove,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    source = _writable_base(db, principal, base_id)
    target = _writable_base(db, principal, payload.target_base_id)
    result = move_folder_to_base(
        db,
        source_base_id=source.id,
        target_base_id=target.id,
        path=payload.path,
        target_folder_path=payload.target_folder_path,
    )
    if result["moved_documents"] or result["moved_folders"]:
        AuditService(db).record(
            action="knowledge.folder.move",
            actor=principal_actor(principal),
            resource=f"knowledge_base:{source.id}",
            decision="allow",
            reason="移动知识库文件夹",
            detail={
                "from_base_id": result["source_base_id"],
                "to_base_id": result["target_base_id"],
                "from_path": result["source_path"],
                "to_path": result["target_path"],
                "moved_documents": result["moved_documents"],
                "moved_folders": result["moved_folders"],
            },
        )
    db.commit()
    return KnowledgeFolderMoveResult(
        source_base_id=str(result["source_base_id"]),
        target_base_id=str(result["target_base_id"]),
        source_path=str(result["source_path"]),
        target_path=str(result["target_path"]),
        moved_documents=int(result["moved_documents"]),
        moved_folders=int(result["moved_folders"]),
    )
