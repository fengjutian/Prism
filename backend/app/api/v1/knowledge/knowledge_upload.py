"""知识库文件上传（multipart）。

单独成一个模块的原因：`UploadFile` / `File(...)` 会让 FastAPI 在**注册路由时**
就要求 `python-multipart`。如果把它留在 `knowledge_routes.py` 里，那么一次
依赖未同步的升级会让**整个应用启动失败**——代价与"上传功能不可用"完全不成比例。

所以这里按依赖是否存在，在 `main.py` 里二选一注册：

- 装了 `python-multipart` → 真正的上传路由；
- 没装 → 一个明确返回 501 的占位路由，其余接口不受影响。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_principal, principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.schemas.dto import ErrorEnvelope, KnowledgeDocumentRead
from app.services.audit.service import AuditService
from app.services.knowledge_base.index_jobs import (
    DOC_PENDING,
    enqueue_index_job,
    safe_display_filename,
    stage_source,
)
from app.services.knowledge_base.parsing import ensure_supported_filename

_ERRORS = {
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
unavailable_router = APIRouter(
    prefix="/api/v1", tags=["knowledge"], dependencies=[Depends(get_principal)]
)


@router.post(
    "/knowledge-bases/{base_id}/documents/upload",
    response_model=KnowledgeDocumentRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def upload_document_file(
    base_id: str,
    file: UploadFile = File(...),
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

    data = await file.read()
    if len(data) > settings.knowledge_max_upload_bytes:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"文件超过上限（{settings.knowledge_max_upload_bytes // 1024 // 1024} MB）",
            status_code=413,
        )

    filename = safe_display_filename(file.filename or "upload.txt")
    # 扩展名是确定的判断，当场拒绝；解析失败（损坏/扫描件）才交给队列。
    ensure_supported_filename(filename)

    # 原件先落暂存目录：worker 要读它，OCR 更需要。
    source_path = stage_source(filename, data)

    document = KnowledgeDocument(
        knowledge_base_id=base.id,
        name=filename,
        content="",
        index_status=DOC_PENDING,
    )
    db.add(document)
    db.flush()
    job = enqueue_index_job(
        db, document=document, filename=filename, source_path=source_path
    )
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


@unavailable_router.post(
    "/knowledge-bases/{base_id}/documents/upload",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
async def upload_document_file_unavailable(
    base_id: str,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "服务端未安装 python-multipart，暂不支持文件上传；"
        "请执行 pip install -r backend/requirements.txt 后重启",
        status_code=501,
    )
