"""记忆 MCP 的访问令牌管理（租户管理员）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission
from app.api.helpers import get_or_404
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import MemoryToken
from app.schemas.dto import MemoryTokenCreate, MemoryTokenCreated, MemoryTokenRead
from app.services.audit.service import AuditService
from app.services.memory_store import tokens

router = APIRouter(prefix="/api/v1", tags=["memory"])


def _read(token: MemoryToken) -> MemoryTokenRead:
    return MemoryTokenRead(
        id=token.id,
        label=token.label,
        prefix=token.token_prefix,
        read_only=token.read_only,
        created_at=token.created_at,
        revoked_at=token.revoked_at,
    )


@router.get("/memories/tokens", response_model=list[MemoryTokenRead])
def list_memory_tokens(
    _principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    return [_read(token) for token in tokens.list_tokens(db)]


@router.post(
    "/memories/tokens",
    response_model=MemoryTokenCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_memory_token(
    payload: MemoryTokenCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    """创建终端凭据；明文只在这里返回一次。"""
    token, raw = tokens.create_token(db, label=payload.label, read_only=payload.read_only)
    AuditService(db).record(
        action="memory.token.create",
        actor=principal_actor(principal),
        resource=f"memory-token:{token.id}",
        decision="allow",
        reason="创建记忆 MCP 令牌",
        detail={"read_only": token.read_only},
    )
    db.commit()
    created = _read(token)
    return MemoryTokenCreated(**created.model_dump(), token=raw)


@router.delete("/memories/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_memory_token(
    token_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    token = get_or_404(db, MemoryToken, token_id, "Memory token")
    if not tokens.revoke_token(db, token_id):
        raise AppError(ErrorCode.CONFLICT, "令牌已吊销", status_code=409)
    AuditService(db).record(
        action="memory.token.revoke",
        actor=principal_actor(principal),
        resource=f"memory-token:{token.id}",
        decision="allow",
        reason="吊销记忆 MCP 令牌",
        detail={},
    )
    db.commit()
    return None
