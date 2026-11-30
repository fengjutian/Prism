"""聊天附件上传（multipart）。

与 `knowledge_upload.py` 同样的理由单独成模块：`UploadFile` / `File(...)` 会让
FastAPI 在**注册路由时**就要求 `python-multipart`。它要是留在主路由文件里，
一次依赖未同步的升级会让**整个应用启动失败**——代价与"上传功能不可用"
完全不成比例。

所以按依赖是否存在，在 `main.py` 里二选一注册：
装了 → 真正的上传路由；没装 → 明确返回 501 的占位路由。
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
from app.models.entities import Conversation
from app.schemas.dto import ErrorEnvelope, MessageAttachmentRead
from app.services.attachments import create_attachment
from app.services.audit import AuditService
from app.services.parsing import extract_text

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    413: {"model": ErrorEnvelope, "description": "文件过大"},
    415: {"model": ErrorEnvelope, "description": "不支持的文件类型"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

# 真实路由：只在 python-multipart 可用时注册
router = APIRouter(prefix="/api/v1", tags=["attachments"], dependencies=[Depends(get_principal)])

# 占位路由：依赖缺失时注册，明确告诉调用方"服务端没装依赖"
unavailable_router = APIRouter(
    prefix="/api/v1", tags=["attachments"], dependencies=[Depends(get_principal)]
)


@router.post(
    "/conversations/{conversation_id}/attachments",
    response_model=MessageAttachmentRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
async def upload_attachment(
    conversation_id: str,
    file: UploadFile = File(...),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """上传一个附件：按扩展名解析成纯文本，登记后可被消息引用。

    只存文本，不存原始文件——原始文件用户自己留着。
    """
    conversation = get_or_404(db, Conversation, conversation_id, "Conversation")

    data = await file.read()
    if len(data) > settings.attachment_max_upload_bytes:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"文件超过上限"
            f"（{settings.attachment_max_upload_bytes // 1024 // 1024} MB）",
            status_code=413,
        )

    filename = file.filename or "upload.txt"
    text = extract_text(filename, data)

    attachment = create_attachment(
        db, conversation=conversation, filename=filename, data=data, text=text
    )
    AuditService(db).record(
        action="message.attachment.upload",
        actor=principal_actor(principal),
        resource=f"message_attachment:{attachment.id}",
        decision="allow",
        reason="上传聊天附件并解析",
        detail={
            "conversation_id": conversation.id,
            "filename": filename,
            "bytes": len(data),
            "chars": len(text),
        },
    )
    db.commit()
    db.refresh(attachment)
    return attachment


@unavailable_router.post(
    "/conversations/{conversation_id}/attachments",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
async def upload_attachment_unavailable(
    conversation_id: str,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "服务端未安装 python-multipart，暂不支持附件上传；"
        "请执行 pip install -r backend/requirements.txt 后重启",
        status_code=501,
    )
