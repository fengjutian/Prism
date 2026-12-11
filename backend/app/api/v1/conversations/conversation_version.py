"""会话历史版本化接口：列出、查看、手动存版、按快照恢复。

恢复**不覆写原会话**：拿快照复制出一个新会话（见 `services/conversations/conversation_history.py`）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.models.entities import Conversation
from app.schemas.conversation_version_dto import (
    ConversationVersionCreate,
    ConversationVersionDetail,
    ConversationVersionList,
    ConversationVersionRead,
    ConversationVersionRestoreResult,
    version_read,
)
from app.schemas.dto import ConversationRead, ErrorEnvelope
from app.services.audit.service import AuditService
from app.services.conversations import conversation_history
from app.services.governance import abac

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "会话或版本不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法或消息过多"},
}

router = APIRouter(prefix="/api/v1", tags=["conversation-versions"], dependencies=[Depends(get_principal)])


def _conversation(db: Session, conversation_id: str, principal: Principal) -> Conversation:
    row = db.get(Conversation, conversation_id)
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "会话不存在", status_code=404)
    abac.enforce(db, principal, action="read", resource_type="conversation", resource=row)
    return row


@router.get(
    "/conversations/{conversation_id}/versions",
    response_model=ConversationVersionList,
    responses=_ERRORS,
)
def list_conversation_versions(
    conversation_id: str,
    limit: int = Query(50, ge=1, le=200),
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _conversation(db, conversation_id, _principal)
    rows = conversation_history.list_versions(db, conversation_id, limit=limit)
    return ConversationVersionList(items=[version_read(row) for row in rows])


@router.post(
    "/conversations/{conversation_id}/versions",
    response_model=ConversationVersionRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_conversation_version(
    conversation_id: str,
    payload: ConversationVersionCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """手动存一版快照（自动存版在每轮对话后由运行时触发）。"""
    conversation = _conversation(db, conversation_id, principal)
    row = conversation_history.create_version(
        db,
        conversation,
        source=conversation_history.SOURCE_MANUAL,
        label=(payload.label or "").strip() or None,
        created_by=principal_actor(principal),
    )
    if row is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "会话版本化被关闭（CONVERSATION_VERSION_RETENTION<=0）",
            status_code=422,
        )
    AuditService(db).record(
        action="conversation.version.created",
        actor=principal_actor(principal),
        resource=f"conversation:{conversation_id}",
        decision="allow",
        reason="手动保存会话版本",
        detail={"version": row.version, "message_count": row.message_count},
    )
    db.commit()
    return version_read(row)


@router.get(
    "/conversations/{conversation_id}/versions/{version}",
    response_model=ConversationVersionDetail,
    responses=_ERRORS,
)
def read_conversation_version(
    conversation_id: str,
    version: int,
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _conversation(db, conversation_id, _principal)
    row = conversation_history.get_version(db, conversation_id, version)
    return ConversationVersionDetail(
        **version_read(row).model_dump(),
        snapshot=list(row.snapshot or []),
        summary=row.summary,
        summary_message_count=row.summary_message_count or 0,
    )


@router.post(
    "/conversations/{conversation_id}/versions/{version}/restore",
    response_model=ConversationVersionRestoreResult,
    responses=_ERRORS,
)
def restore_conversation_version(
    conversation_id: str,
    version: int,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """按快照新建一个会话；原会话保持不动。"""
    conversation = _conversation(db, conversation_id, principal)
    row = conversation_history.get_version(db, conversation_id, version)

    restored, count = conversation_history.restore_version(db, conversation, row)
    AuditService(db).record(
        action="conversation.version.restored",
        actor=principal_actor(principal),
        resource=f"conversation:{conversation_id}",
        decision="allow",
        reason="按会话版本恢复",
        detail={
            "version": version,
            "restored_conversation_id": restored.id,
            "message_count": count,
        },
    )
    db.commit()
    return ConversationVersionRestoreResult(
        conversation=ConversationRead.model_validate(restored),
        message_count=count,
        version=version,
        restored_from=conversation_id,
    )
