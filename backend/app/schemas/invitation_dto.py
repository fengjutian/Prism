"""成员邀请的请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.dto import UtcDatetime


class InvitationCreate(BaseModel):
    email: str = Field(..., max_length=320)
    role: str = Field(default="viewer", max_length=20)
    provider: str = Field(default="oidc", max_length=20)
    ttl_hours: int = Field(default=168, ge=1, le=720)


class InvitationRead(BaseModel):
    id: str
    email: str
    provider: str
    role: str
    invited_by: str | None = None
    expires_at: UtcDatetime
    accepted_at: UtcDatetime | None = None
    created_at: UtcDatetime
    status: str


class InvitationCreated(InvitationRead):
    # 明文令牌**只在这里出现一次**；列表接口永远不返回。
    token: str


class InvitationAccept(BaseModel):
    token: str = Field(..., max_length=200)


class InvitationAcceptResult(BaseModel):
    membership_id: str
    tenant_id: str
    subject: str
    role: str
