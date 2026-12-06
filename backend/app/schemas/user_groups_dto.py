"""用户组与按组共享的请求 / 响应模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.dto import UtcDatetime

SharePermission = Literal["read", "use"]


class UserGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class UserGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class UserGroupMemberRead(BaseModel):
    user_id: str
    display_name: str = ""
    subject: str = ""


class UserGroupRead(BaseModel):
    id: str
    name: str
    description: str = ""
    created_by: str | None = None
    member_count: int = 0
    created_at: UtcDatetime
    updated_at: UtcDatetime


class UserGroupDetail(UserGroupRead):
    members: list[UserGroupMemberRead] = Field(default_factory=list)


class GroupMembersReplace(BaseModel):
    user_ids: list[str] = Field(default_factory=list, max_length=500)


class ResourceGrantWrite(BaseModel):
    group_id: str = Field(min_length=1, max_length=36)
    permission: SharePermission = "read"


class ResourceGrantRead(BaseModel):
    id: str
    group_id: str
    group_name: str = ""
    permission: str
    created_at: UtcDatetime


class ResourceGrantsReplace(BaseModel):
    grants: list[ResourceGrantWrite] = Field(default_factory=list, max_length=100)


class AgentAccessRead(BaseModel):
    """「这个 Agent 共享给了谁」+「我为什么能看它」。"""

    agent_id: str
    owner_id: str | None = None
    grants: list[ResourceGrantRead] = Field(default_factory=list)
    my_permission: str | None = None
