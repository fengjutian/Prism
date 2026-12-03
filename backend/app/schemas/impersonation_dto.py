"""跨租户 impersonation 的请求 / 响应模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.dto import UtcDatetime


class ImpersonationGrantCreate(BaseModel):
    tenant_id: str = Field(..., min_length=1, max_length=36)
    target_user: str | None = Field(default=None, max_length=200)
    reason: str = Field(..., min_length=5, max_length=500)
    mode: Literal["read_only", "read_write"] = "read_only"
    ttl_minutes: int = Field(default=30, ge=1, le=480)


class ImpersonationGrantRead(BaseModel):
    id: str
    tenant_id: str
    grantor: str
    target_user: str | None = None
    reason: str
    mode: str
    expires_at: UtcDatetime
    revoked_at: UtcDatetime | None = None
    created_at: UtcDatetime


class ImpersonationGrantCreated(ImpersonationGrantRead):
    # 明文令牌只在这里出现一次；之后只存 SHA-256。
    token: str


class ImpersonationCurrent(BaseModel):
    active: bool
    tenant_id: str | None = None
    grantor: str = ""
    mode: str = ""


class ImpersonationEndResult(BaseModel):
    ended: bool
