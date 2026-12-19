"""知识库文件上传（multipart）。

单独成一个模块的原因：`UploadFile` / `File(...)` 会让 FastAPI 在**注册路由时**
就要求 `python-multipart`。如果把它留在 `knowledge_routes.py` 里，那么一次
依赖未同步的升级会让**整个应用启动失败**——代价与"上传功能不可用"完全不成比例。

所以这里按依赖是否存在，在 `main.py` 里二选一注册：

- 装了 `python-multipart` → 真正的上传路由；
- 没装 → 一个明确返回 501 的占位路由，其余接口不受影响。
"""

from __future__ import annotations

from hashlib import sha256

from fastapi import APIRouter, Depends, File, Form, Path, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.schemas.dto import ErrorEnvelope, IndexJobRead, KnowledgeDocumentRead, KnowledgeFolderSyncResult
from app.services.audit.service import AuditService
from app.services.governance import abac, sensitivity
from app.services.knowledge_base import originals
from app.services.knowledge_base.folders import validate_folder_path
from app.services.knowledge_base.index_jobs import (
    DOC_PENDING,
    DOC_READY,
    JOB_FAILED,
    JOB_PENDING,
    JOB_RUNNING,
    begin_document_update,
    busy_document,
    discard_source,
    enqueue_index_job,
    latest_job_for_document,
    safe_display_filename,
    stage_source,
)
from app.services.knowledge_base.knowledge import lock_knowledge_base
from app.services.knowledge_base.parsing import ensure_supported_filename

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    413: {"model": ErrorEnvelope, "description": "文件过大"},
    415: {"model": ErrorEnvelope, "description": "不支持的文件类型"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

# 真实路由：只在 python-multipart 可用时注册
router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])

# 占位路由：依赖缺失时注册，明确告诉调用方"服务端没装依赖"
unavailable_router = APIRouter(prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)])


async def _validated_upload(file: UploadFile) -> tuple[str, bytes]:
    limit = settings.knowledge_max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"文件超过上限（{limit // 1024 // 1024} MB）",
            status_code=413,
        )
    filename = safe_display_filename(file.filename or "upload.txt")
    ensure_supported_filename(filename)
    return filename, data


@router.post(
    "/knowledge-bases/{base_id}/documents/upload",
    response_model=KnowledgeDocumentRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def upload_document_file(
    base_id: str,
    file: UploadFile = File(...),
    folder_path: str = Form("", max_length=1024),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """上传文件导入：排队 → 后台解析/OCR → 切块入库。

    请求内只做**确定且快**的事：大小校验、扩展名快筛、暂存原件、建文档、
    排队。慢的那一步（PDF 解析、Office 解压、OCR）在后台 worker 里做。

    所以 201 **不代表内容已经可检索**——看返回里的 `index_status`：
    `pending` 是排队中，`ready` 才是能搜，`failed` 看 `index_error`。
    """
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")

    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    folder_path = validate_folder_path(folder_path)
    filename, data = await _validated_upload(file)

    # 原件先落暂存目录：worker 要读它，OCR 更需要。
    source_path = stage_source(filename, data)

    document = KnowledgeDocument(
        knowledge_base_id=base.id,
        name=filename,
        folder_path=folder_path,
        content="",
        index_status=DOC_PENDING,
        sensitivity=sensitivity.normalize_or(base.sensitivity, sensitivity.default_level()),
        sensitivity_source="inherited",
    )
    db.add(document)
    db.flush()
    # 开关关着时是空操作；开着就把原始字节落到存储后端（见 originals.py）。
    originals.store(document, filename, data, keep=originals.enabled_for(base))
    job = enqueue_index_job(db, document=document, filename=filename, source_path=source_path)
    AuditService(db).record(
        action="knowledge.document.upload",
        actor=principal_actor(principal),
        resource=f"knowledge_document:{document.id}",
        decision="allow",
        reason="上传文件并排队索引",
        detail={
            "knowledge_base_id": base.id,
            "filename": filename,
            "bytes": len(data),
            "index_job_id": job.id,
        },
    )
    db.commit()
    db.refresh(document)
    return document


@router.post(
    "/knowledge-bases/{base_id}/documents/{document_id}/replace",
    response_model=IndexJobRead,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
async def replace_document_file(
    base_id: str,
    document_id: str,
    file: UploadFile = File(...),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    document = get_or_404(db, KnowledgeDocument, document_id, "Knowledge document")
    if document.knowledge_base_id != base.id:
        raise AppError(ErrorCode.NOT_FOUND, "Knowledge document not found", status_code=404)
    if document.index_status != DOC_READY:
        raise AppError(ErrorCode.CONFLICT, "只能替换当前可检索的文档", status_code=409)
    filename, data = await _validated_upload(file)
    begin_document_update(db, document)
    previous = latest_job_for_document(db, document.id)
    if previous is not None and previous.status in {JOB_PENDING, JOB_RUNNING}:
        raise busy_document()
    obsolete_source = ""
    if previous is not None and previous.status == JOB_FAILED:
        obsolete_source = previous.source_path
        previous.source_path = ""
    source_path = stage_source(filename, data)
    try:
        job = enqueue_index_job(db, document=document, filename=filename, source_path=source_path)
        # 替换时旧原件在 store() 里先被删掉，再写新的一份。
        originals.store(document, filename, data, keep=originals.enabled_for(base))
        document.sync_digest = ""
        AuditService(db).record(
            action="knowledge.document.replace",
            actor=principal_actor(principal),
            resource=f"knowledge_document:{document.id}",
            decision="allow",
            reason="上传新版文件并保留已发布索引",
            detail={"knowledge_base_id": base.id, "filename": filename, "index_job_id": job.id},
        )
        db.commit()
    except Exception:
        db.rollback()
        discard_source(source_path)
        raise
    discard_source(obsolete_source)
    db.refresh(job)
    return job


@router.post(
    "/knowledge-bases/{base_id}/folder-sync/{source_key}/files",
    response_model=KnowledgeFolderSyncResult,
    responses=_ERRORS,
)
async def sync_folder_file(
    base_id: str,
    source_key: str = Path(pattern=r"^[0-9a-f]{64}$"),
    file: UploadFile = File(...),
    relative_path: str = Form(..., min_length=1, max_length=1024),
    parent_folder: str = Form("", max_length=1024),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    base = get_or_404(db, KnowledgeBase, base_id, "Knowledge base")
    abac.enforce(db, principal, action="write", resource_type="knowledge_base", resource=base)
    relative_path = validate_folder_path(relative_path)
    parent_folder = validate_folder_path(parent_folder)
    folder_path = validate_folder_path(
        "/".join(part for part in (parent_folder, relative_path.rpartition("/")[0]) if part)
    )
    filename, data = await _validated_upload(file)
    digest = sha256(data).hexdigest()
    lock_knowledge_base(db, base_id)
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.knowledge_base_id == base_id,
            KnowledgeDocument.sync_source_key == source_key,
            KnowledgeDocument.sync_relative_path == relative_path,
        )
    )
    obsolete_source = ""
    if document is None:
        document = KnowledgeDocument(
            knowledge_base_id=base_id,
            name=filename,
            folder_path=folder_path,
            content="",
            index_status=DOC_PENDING,
            sync_source_key=source_key,
            sync_relative_path=relative_path,
            sensitivity=sensitivity.normalize_or(base.sensitivity, sensitivity.default_level()),
            sensitivity_source="inherited",
        )
        db.add(document)
        db.flush()
    else:
        if (
            document.sync_digest == digest
            and document.index_status != JOB_FAILED
            and document.update_status != JOB_FAILED
        ):
            return KnowledgeFolderSyncResult(document_id=document.id, status="unchanged")
        previous = latest_job_for_document(db, document.id)
        if previous is not None and previous.status in {JOB_PENDING, JOB_RUNNING}:
            raise busy_document()
        if document.index_status == DOC_READY:
            begin_document_update(db, document)
        else:
            document.index_status = DOC_PENDING
            document.index_error = ""
        if previous is not None and previous.status == JOB_FAILED:
            obsolete_source = previous.source_path
            previous.source_path = ""
    source_path = stage_source(filename, data)
    try:
        document.sync_digest = digest
        job = enqueue_index_job(db, document=document, filename=filename, source_path=source_path)
        originals.store(document, filename, data, keep=originals.enabled_for(base))
        AuditService(db).record(
            action="knowledge.folder_sync.queue",
            actor=principal_actor(principal),
            resource=f"knowledge_document:{document.id}",
            decision="allow",
            reason="提交本地目录同步",
            detail={"index_job_id": job.id},
        )
        document_id = document.id
        db.commit()
    except Exception:
        db.rollback()
        discard_source(source_path)
        raise
    discard_source(obsolete_source)
    return KnowledgeFolderSyncResult(document_id=document_id, status="queued")


@unavailable_router.post(
    "/knowledge-bases/{base_id}/folder-sync/{source_key}/files",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
@unavailable_router.post(
    "/knowledge-bases/{base_id}/documents/upload",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
@unavailable_router.post(
    "/knowledge-bases/{base_id}/documents/{document_id}/replace",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
async def upload_document_file_unavailable(
    base_id: str,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "服务端未安装 python-multipart，暂不支持文件上传；请执行 pip install -r backend/requirements.txt 后重启",
        status_code=501,
    )
