"""记忆 MCP 的窄凭据：每个终端一把，只读或读写，可单独吊销。

与 API Key 的区别：
- 只用于 ``/api/v1/mcp/memory``，不携带用户身份、不继承成员关系；
- ``read_only`` 的凭据只有 ``read``，写工具会返回 ``isError``；
- 明文只在创建时显示一次，库里存 SHA-256。
"""

from __future__ import annotations

import hashlib
import secrets
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_AGENTS, Principal
from app.models.entities import MemoryToken, now_utc

TOKEN_PREFIX = "mmt_"


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_token(db: Session, *, label: str, read_only: bool) -> tuple[MemoryToken, str]:
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = MemoryToken(
        id=str(uuid4()),
        label=label.strip()[:120] or "terminal",
        token_hash=_hash(raw),
        token_prefix=raw[:12],
        read_only=read_only,
    )
    db.add(token)
    db.flush()
    return token, raw


def list_tokens(db: Session) -> list[MemoryToken]:
    return list(db.scalars(select(MemoryToken).order_by(MemoryToken.created_at.desc())))


def revoke_token(db: Session, token_id: str) -> bool:
    token = db.get(MemoryToken, token_id)
    if token is None or token.revoked_at is not None:
        return False
    token.revoked_at = now_utc()
    db.flush()
    return True


def principal_for_token(db: Session, raw: str) -> Principal:
    token = db.scalar(select(MemoryToken).where(MemoryToken.token_hash == _hash(raw)))
    if token is None or token.revoked_at is not None:
        raise AppError(ErrorCode.UNAUTHORIZED, "无效或已吊销的记忆令牌", status_code=401)
    permissions = {READ} if token.read_only else {READ, WRITE_AGENTS}
    return Principal(
        key_id=f"mmt:{token.id}",
        name=f"memory:{token.label}",
        role="memory",
        permissions=frozenset(permissions),
        auth_method="memory_token",
        tenant_id=token.tenant_id,
    )


__all__ = [
    "TOKEN_PREFIX",
    "create_token",
    "list_tokens",
    "principal_for_token",
    "revoke_token",
]
