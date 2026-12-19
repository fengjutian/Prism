"""外部知识库推送式增量同步 API。

外部系统用 API Key（WRITE_AGENTS）按 `external_source + external_id` 幂等推送文档：
重复推送同一内容返回 `unchanged`，内容变化则原地更新，删除按外部 ID 移除。
同步文档仍落在普通知识库文档表里，权限、敏感度、引用与检索规则与普通文档一致。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.api.v1.knowledge.common import _ERRORS
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase
from app.schemas.dto import (
    ExternalDocumentSyncResult,
    ExternalDocumentUpsert,
    KnowledgeDocumentRead,
    Page,
    as_read,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base.external_sync import (
    delete_external_document,
    list_external_documents,
    upsert_external_document,
)
from app.services.knowledge_base.folders import validate_folder_path

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])

def _base(db: Session, principal: Principal, base_id: str) -> KnowledgeBase:
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    return base


@router.put(
    "/knowledge-bases/{base_id}/external/documents/{external_id}",
    response_model=ExternalDocumentSyncResult,
    responses=_ERRORS,
)
def upsert_external(
    base_id: str,
    payload: ExternalDocumentUpsert,
    external_id: str = Path(min_length=1, max_length=200),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = _base(db, principal, base_id)
    document, result = upsert_external_document(
        db,
        base,
        external_source=payload.external_source,
        external_id=external_id,
        name=payload.name,
        content=payload.content,
        folder_path=validate_folder_path(payload.folder_path),
        category=payload.category,
        source=payload.source,
        tags=payload.tags,
        sensitivity_level=payload.sensitivity,
    )
    AuditService(db).record(
        action="knowledge.external.document.upsert",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document.id}",
        decision="allow",
        reason="外部知识库同步文档",
        detail={
            "knowledge_base_id": base.id,
            "external_source": payload.external_source,
            "external_id": external_id,
            "status": result,
        },
    )
    db.commit()
    db.refresh(document)
    return ExternalDocumentSyncResult(document_id=document.id, status=result)


@router.delete(
    "/knowledge-bases/{base_id}/external/documents/{external_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_external(
    base_id: str,
    external_id: str = Path(min_length=1, max_length=200),
    external_source: str = Query("default", min_length=1, max_length=120),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = _base(db, principal, base_id)
    document = delete_external_document(
        db, base, external_source=external_source, external_id=external_id
    )
    AuditService(db).record(
        action="knowledge.external.document.delete",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document.id}",
        decision="allow",
        reason="外部知识库删除同步文档",
        detail={"knowledge_base_id": base.id},
    )
    db.commit()
    return None


@router.get(
    "/knowledge-bases/{base_id}/external/documents",
    response_model=Page[KnowledgeDocumentRead],
    responses=_ERRORS,
)
def list_external(
    base_id: str,
    external_source: str = Query("default", min_length=1, max_length=120),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = _base(db, principal, base_id)
    items, total = list_external_documents(
        db, base, external_source=external_source, limit=limit, offset=offset
    )
    return Page[KnowledgeDocumentRead](
        items=as_read(KnowledgeDocumentRead, items), total=total, limit=limit, offset=offset
    )
