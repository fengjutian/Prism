"""成员邀请的请求 / 响应模型。

字段名与邀请表一一对应，但**没有 token_hash**：摘要不进接口。
令牌明文只在 `InvitationCreated` 里出现一次（创建响应），列表接口永远不回传。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.dto import UtcDatetime


class InvitationCreate(BaseModel):
    """建邀请。邮箱必填——它是接受时认领身份的唯一线索。"""

    email: str = Field(..., min_length=3, max_length=320)
    # 接受后授予的租户内角色
    role: Literal["admin", "developer", "viewer"] = "viewer"
    # 接受时用哪条路径拿身份：oidc / local / ldap
    provider: Literal["oidc", "local", "ldap"] = "oidc"
    # 有效期（小时）。默认 3 天，上限 30 天。
    expires_in_hours: int = Field(default=72, ge=1, le=720)


class InvitationRead(BaseModel):
    """列表里的邀请。**没有令牌**：明文只在创建响应里出现过。"""

    model_config = {"from_attributes": True}

    id: str
    email: str
    provider: str
    role: str
    invited_by: str | None = None
    expires_at: UtcDatetime
    accepted_at: UtcDatetime | None = None
    created_at: UtcDatetime
    # pending / accepted / expired
    status: str


class InvitationCreated(InvitationRead):
    """创建响应：**唯一**带令牌明文的地方，由管理员自行转发给被邀人。"""

    token: str


class InvitationAccept(BaseModel):
    """接受邀请。只需要令牌——这个端点不要求登录态。"""

    token: str = Field(..., min_length=8, max_length=200)


class InvitationAcceptResult(BaseModel):
    """接受结果：被邀人在目标租户里拿到的成员关系。"""

    membership_id: str
    tenant_id: str
    subject: str
    role: str
