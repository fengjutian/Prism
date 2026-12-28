"""当前登录人的资料与头像（自助接口）。

和 `/api/v1/users`（管理员管别人）刻意分开：

- 这里的每个端点只作用在**请求者自己**身上，不需要管理员权限，
  viewer 也能改自己的显示名和头像；
- 路径挂在 `/me` 下，语义就是「我」，没有任何 `user_id` 入参——
  少一个参数就少一类越权可能。

头像的读/删在这里，上传在 `avatar_upload.py`：`UploadFile` 会让 FastAPI 在
**注册路由时**要求 `python-multipart`，放在这里会让整个应用起不来。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor
from app.core.security import Principal
from app.db.session import get_db
from app.models.entities import User
from app.schemas.dto import ErrorEnvelope
from app.services.agents.catalog import avatars
from app.services.audit.service import AuditService
from app.services.identity import profile

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    404: {"model": ErrorEnvelope, "description": "没有头像或用户不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

router = APIRouter(prefix="/api/v1", tags=["profile"], dependencies=[Depends(get_principal)])


class ProfileRead(BaseModel):
    """资料页需要的全部字段（不含任何凭据）。"""

    id: str
    name: str
    email: str
    # 角色与登录方式属于「身份」，只读展示。
    role: str
    auth_method: str
    auth_source: str
    platform_admin: bool
    tenant_id: str
    avatar_sha256: str | None = None
    avatar_updated_at: datetime | None = None
    created_at: datetime | None = None


class ProfileUpdate(BaseModel):
    """只允许改这两项。

    不传 = 不动；邮箱传空串 = 清掉。角色/用户名/租户都不在这里：
    它们是身份系统的事实，不该由资料页改写。
    """

    name: str | None = Field(default=None, max_length=profile.MAX_DISPLAY_NAME)
    email: str | None = Field(default=None, max_length=profile.MAX_EMAIL)


def _read(user: User, principal: Principal) -> ProfileRead:
    return ProfileRead(
        id=user.id,
        name=user.display_name or principal.name,
        email=user.email or "",
        role=principal.role,
        auth_method=principal.auth_method,
        auth_source=user.auth_source,
        platform_admin=principal.platform_admin,
        tenant_id=user.tenant_id,
        avatar_sha256=user.avatar_sha256,
        avatar_updated_at=user.avatar_updated_at,
        created_at=user.created_at,
    )


@router.get("/me/profile", response_model=ProfileRead, responses=_ERRORS)
def read_profile(
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """我自己的资料。"""
    return _read(profile.current_user(db, principal), principal)


@router.patch("/me/profile", response_model=ProfileRead, responses=_ERRORS)
def update_profile(
    payload: ProfileUpdate,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """改显示名 / 邮箱。返回改完后的完整资料，调用方不必再读一次。"""
    user = profile.current_user(db, principal)
    fields = payload.model_fields_set
    changed = [key for key in ("name", "email") if key in fields]
    if not changed:
        return _read(user, principal)

    profile.update_profile(
        db,
        user,
        name=payload.name if "name" in fields else None,
        email=payload.email if "email" in fields else None,
    )
    AuditService(db).record(
        action="user.profile.update",
        actor=principal_actor(principal),
        resource=f"user:{user.id}",
        decision="allow",
        reason="更新个人资料",
        detail={"fields": changed},
    )
    db.commit()
    return _read(user, principal)


@router.get(
    "/me/avatar",
    responses={
        200: {"content": {"image/png": {}, "image/jpeg": {}, "image/webp": {}}},
        **_ERRORS,
    },
)
def get_my_avatar(
    request: Request,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """我的头像二进制。`ETag` 用内容 SHA-256，换头像必然换 ETag。"""
    user = profile.current_user(db, principal)
    data, content_type = avatars.read_avatar(user)

    etag = f'"{user.avatar_sha256}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "ETag": etag,
            # private：头像是个人数据，不允许中间代理缓存给别人。
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.delete("/me/avatar", status_code=status.HTTP_204_NO_CONTENT, responses=_ERRORS)
def delete_my_avatar(
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    """恢复成生成头像（DiceBear）。没有头像时也返回 204（幂等）。"""
    user = profile.current_user(db, principal)
    avatars.delete_avatar(db, user)
    AuditService(db).record(
        action="user.avatar.delete",
        actor=principal_actor(principal),
        resource=f"user:{user.id}",
        decision="allow",
        reason="删除自定义头像",
        detail={},
    )
    db.commit()
    return None
