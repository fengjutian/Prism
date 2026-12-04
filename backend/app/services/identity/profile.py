"""当前身份的资料：读取、改名/邮箱、头像归属。

为什么单独一层：`/me` 与 `PATCH /me` 必须返回**同一个**结构，否则前端保存后
标题栏和资料页会短暂对不上（一边是新名字、一边是旧名字）。把拼装逻辑放在
这里，两个端点共用一份。

资料是**按人**存的（`Principal.user_id` → `users.id`），不是按凭据：同一个人
用两把密钥登录看到的必须是同一套资料。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.models.entities import User
from app.schemas.dto import MeRead
from app.services.identity.users import UserService

MAX_DISPLAY_NAME = 120
MAX_EMAIL = 320


def current_user(db: Session, principal: Principal) -> User:
    """当前请求代表的「人」。

    `get_principal` 已经用 `resolve_principal_user()` 把三类凭据都落到具体的
    人（API Key 没绑人就自动建档），所以这里拿不到只可能是数据被删了。
    """
    user = UserService(db).get(principal.user_id)
    if user is None:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "当前凭据没有关联的用户资料，请重新登录后再试",
            status_code=404,
        )
    return user


def me_read(principal: Principal, user: User | None) -> MeRead:
    """把身份 + 人档案拼成前端用的 `/me` 结构。"""
    return MeRead(
        key_id=principal.key_id,
        name=(user.display_name if user and user.display_name else principal.name),
        role=principal.role,
        permissions=sorted(principal.permissions),
        auth_method=principal.auth_method,
        platform_admin=principal.platform_admin,
        impersonator=principal.impersonator,
        impersonation_mode=principal.impersonation_mode,
        system_prompt_max_chars=settings.system_prompt_limit,
        email=(user.email or "") if user else "",
        auth_source=user.auth_source if user else "",
        avatar_sha256=user.avatar_sha256 if user else None,
    )


def normalize_display_name(value: str) -> str:
    name = (value or "").strip()
    if not name:
        raise AppError(ErrorCode.VALIDATION_ERROR, "显示名称不能为空", status_code=422)
    if len(name) > MAX_DISPLAY_NAME:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"显示名称不能超过 {MAX_DISPLAY_NAME} 个字符",
            status_code=422,
        )
    return name


def normalize_email(value: str) -> str | None:
    """空串表示「清掉邮箱」；其余只做最基本的形状校验。

    不做 RFC 5322 全量校验：过于严格的正则会把合法地址判死，
    而邮箱在这里只用于邀请认领，写错了顶多是收不到邀请。
    """
    email = (value or "").strip()
    if not email:
        return None
    if "@" not in email or len(email) > MAX_EMAIL:
        raise AppError(ErrorCode.VALIDATION_ERROR, "邮箱格式不正确", status_code=422)
    return email


def update_profile(db: Session, user: User, *, name: str | None, email: str | None) -> User:
    """按传入的字段更新资料；`None` 表示「这一项不动」。"""
    if name is not None:
        user.display_name = normalize_display_name(name)
    if email is not None:
        user.email = normalize_email(email)
    db.commit()
    db.refresh(user)
    return user
