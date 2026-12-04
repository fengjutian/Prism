"""知识库：建库、导入文档、检索。"""

from __future__ import annotations

from hashlib import sha256

from fastapi import APIRouter, Depends, Path, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import delete, func, or_, select, union
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import IndexJob, KnowledgeBase, KnowledgeChunk, KnowledgeDocument, KnowledgeFolder
from app.schemas.dto import (
    ErrorEnvelope,
    IndexJobRead,
    KnowledgeBaseCreate,
    KnowledgeBaseRead,
    KnowledgeBaseUpdate,
    KnowledgeChunkCorrection,
    KnowledgeChunkRead,
    KnowledgeDocumentCounts,
    KnowledgeDocumentCreate,
    KnowledgeDocumentMetadata,
    KnowledgeDocumentRead,
    KnowledgeDocumentRename,
    KnowledgeDocumentTextRead,
    KnowledgeDocumentTextUpdate,
    KnowledgeFolderPath,
    KnowledgeFolderRead,
    KnowledgeFolderSyncEntry,
    KnowledgePassage,
    Page,
)
from app.services.audit.service import AuditService
from app.services.governance import abac
from app.services.knowledge_base.folders import ensure_knowledge_folder, validate_folder_path
from app.services.knowledge_base.index_jobs import (
    JOB_FAILED,
    JOB_PENDING,
    JOB_PENDING,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    begin_document_update,
    busy_document,
    enqueue_index_job,
    latest_job_for_document,
    resolve_source,
)
from app.services.knowledge_base.knowledge import (
    add_document,
    correct_document_chunk,
    delete_document,
    list_visible_bases,
    lock_knowledge_base,
)

_ORIGINAL_PREVIEW_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".bmp": "image/bmp",
}

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


def _base_reads(db: Session, bases: list[KnowledgeBase]) -> list[KnowledgeBaseRead]:
    counts = {base.id: KnowledgeDocumentCounts() for base in bases}
    if not counts:
        return []
    rows = db.execute(select(
        KnowledgeDocument.knowledge_base_id, KnowledgeDocument.index_status,
        KnowledgeDocument.update_status, func.count(),
    ).where(KnowledgeDocument.knowledge_base_id.in_(counts)).group_by(
        KnowledgeDocument.knowledge_base_id, KnowledgeDocument.index_status, KnowledgeDocument.update_status,
    ))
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
    return Page[KnowledgeBaseRead](items=_base_reads(db, list(items)), total=total, limit=limit, offset=offset)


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
    return _base_reads(db, [base])[0]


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
    abac.enforce(
        db, principal, action="write", resource_type="knowledge_base", resource=base
    )
    document = add_document(
        db, knowledge_base=base, name=payload.name, content=payload.content,
        folder_path=validate_folder_path(payload.folder_path),
    )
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
    failed_only: bool = False,
    folder: str | None = Query(None, max_length=1024),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(
        db, principal, action="read", resource_type="knowledge_base", resource=base
    )
    conditions = [KnowledgeDocument.knowledge_base_id == base_id]
    if folder is not None:
        conditions.append(KnowledgeDocument.folder_path == validate_folder_path(folder))
    if failed_only:
        conditions.append(or_(
            KnowledgeDocument.index_status == "failed", KnowledgeDocument.update_status == "failed",
        ))
    total = (
        db.scalar(
            select(func.count())
            .select_from(KnowledgeDocument)
            .where(*conditions)
        )
        or 0
    )
    items = db.scalars(
        select(KnowledgeDocument)
        .where(*conditions)
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return Page[KnowledgeDocumentRead](items=items, total=total, limit=limit, offset=offset)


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
        KnowledgeDocument.knowledge_base_id == base.id, column != "",
        column.startswith(prefix, autoescape=True),
    )
    explicit_paths = select(KnowledgeFolder.path).where(
        KnowledgeFolder.knowledge_base_id == base.id,
        KnowledgeFolder.path.startswith(prefix, autoescape=True),
    )
    paths = db.scalars(union(document_paths, explicit_paths))
    children = sorted({
        path[len(prefix):].partition("/")[0]
        for path in paths if len(path) > len(prefix) and path.startswith(prefix)
    })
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
        select(KnowledgeDocument).where(*conditions)
        .order_by(KnowledgeDocument.sync_relative_path, KnowledgeDocument.id).offset(offset).limit(limit)
    ).all()
    return Page[KnowledgeFolderSyncEntry](
        items=[KnowledgeFolderSyncEntry.model_validate(item) for item in items],
        total=total, limit=limit, offset=offset,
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
    document = db.scalar(select(KnowledgeDocument).where(
        KnowledgeDocument.id == document_id,
        KnowledgeDocument.knowledge_base_id == base_id,
        KnowledgeDocument.sync_source_key == source_key,
    ))
    if document is None:
        raise AppError(ErrorCode.NOT_FOUND, "Folder sync document not found", status_code=404)
    if document.sync_digest != digest or JOB_PENDING in (document.index_status, document.update_status):
        raise AppError(ErrorCode.CONFLICT, "同步文档已变化或正在索引，请重新预览", status_code=409)
    delete_document(db, document)
    AuditService(db).record(
        action="knowledge.folder_sync.remove", actor=principal_actor(principal),
        resource=f"knowledge_document:{document_id}", decision="allow",
        reason="移除本地目录已不存在的同步文档", detail={"knowledge_base_id": base_id},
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
            action="knowledge.folder.create", actor=principal_actor(principal),
            resource=f"knowledge_base:{base.id}", decision="allow",
            reason="创建知识库文件夹", detail={"folder_path": path},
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
            action="knowledge.document.move", actor=principal_actor(principal),
            resource=f"knowledge_document:{document.id}", decision="allow",
            reason="移动知识库文档", detail={"from_folder": previous, "to_folder": path},
        )
    db.commit()
    return document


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
    payload: KnowledgeDocumentMetadata,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != base.id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)
    fields = payload.model_dump(exclude_unset=True)
    for field, value in fields.items():
        setattr(document, field, value.strip())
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
                headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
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
