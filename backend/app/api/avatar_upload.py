"""上传 Agent 头像（multipart）。

单独成模块的原因与知识库上传相同：`UploadFile` 会让 FastAPI 在**注册路由时**
要求 `python-multipart`。放在 `avatar_routes.py` 里会让整个应用起不来，
所以按依赖是否存在，在 `main.py` 里二选一注册。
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
from app.models.entities import Agent
from app.schemas.dto import AgentRead, ErrorEnvelope
from app.services import abac, avatars
from app.services.audit import AuditService

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    413: {"model": ErrorEnvelope, "description": "文件过大"},
    415: {"model": ErrorEnvelope, "description": "不支持的图片类型"},
    422: {"model": ErrorEnvelope, "description": "图片无法解码或尺寸过大"},
}

router = APIRouter(prefix="/api/v1", tags=["avatars"])
unavailable_router = APIRouter(prefix="/api/v1", tags=["avatars"])


@router.put("/agents/{agent_id}/avatar", response_model=AgentRead, responses=_ERRORS)
async def upload_avatar(
    agent_id: str,
    file: UploadFile = File(...),
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """上传/替换头像。返回更新后的 Agent（含 `avatar_sha256`）。"""
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)

    # 多读一个字节就能判断「是否超限」，避免把超大文件整个读进内存再拒绝。
    data = await file.read(settings.avatar_max_bytes + 1)
    if len(data) > settings.avatar_max_bytes:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"头像不能超过 {settings.avatar_max_bytes // 1024} KB",
            status_code=413,
        )

    avatars.store_avatar(db, agent, data)
    AuditService(db).record(
        action="agent.avatar.update",
        actor=principal_actor(principal),
        resource=f"agent:{agent_id}",
        decision="allow",
        reason="上传自定义头像",
        detail={
            "content_type": agent.avatar_content_type,
            "bytes": len(data),
            "sha256": agent.avatar_sha256,
        },
    )
    db.commit()
    db.refresh(agent)
    return agent


@unavailable_router.put(
    "/agents/{agent_id}/avatar",
    status_code=status.HTTP_501_NOT_IMPLEMENTED,
    responses=_ERRORS,
)
async def upload_avatar_unavailable(
    agent_id: str,
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
):
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "服务端未安装 python-multipart，暂不支持头像上传；"
        "请执行 pip install -r backend/requirements.txt 后重启",
        status_code=501,
    )
