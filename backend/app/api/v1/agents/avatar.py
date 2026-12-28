"""读取与删除 Agent 头像（不涉及 multipart，可无条件注册）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.security import READ, WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.schemas.dto import ErrorEnvelope
from app.services.agents.catalog import avatars
from app.services.audit.service import AuditService
from app.services.governance import abac

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
}

router = APIRouter(prefix="/api/v1", tags=["avatars"])


@router.get(
    "/agents/{agent_id}/avatar",
    responses={
        200: {"content": {"image/png": {}, "image/jpeg": {}, "image/webp": {}}},
        **_ERRORS,
    },
)
def get_avatar(
    agent_id: str,
    request: Request,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """返回头像二进制。

    `ETag` 用内容 SHA-256：换头像必然换 ETag，客户端可放心长缓存。
    """
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="read", resource_type="agent", resource=agent)
    data, content_type = avatars.read_avatar(agent)

    etag = f'"{agent.avatar_sha256}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "ETag": etag,
            # private：头像属于租户数据，不允许中间代理缓存给别的租户。
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.delete(
    "/agents/{agent_id}/avatar",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def delete_avatar(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    avatars.delete_avatar(db, agent)
    AuditService(db).record(
        action="agent.avatar.delete",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="删除自定义头像",
        detail={},
    )
    db.commit()
    return None
