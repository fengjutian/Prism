"""用户（人）的建档与查询。

为什么要有这一层：偏好这类个人数据应该归属到**人**，而不是归属到**凭据**。
API Key 模式下一个人往往有多把密钥（工作机 + CI + 备份），按密钥存偏好会把
「一个人」切成「几把钥匙」，同一个人登录两次看到两套偏好。

`subject` 是租户内唯一的外部标识，约定：

- OIDC → `oidc:<sub>`；
- 密钥自动建档 → `api_key:<key_id>`；
- 管理员手工建人 → `local:<任意>`。

`User` 继承 `TenantScoped`，因此同一个人在两个租户里是**两条独立记录**：
租户过滤由 ORM 统一施加（见 `app/db/tenancy.py`），跨租户读必须显式带
`INCLUDE_ALL_TENANTS`。
"""

from __future__ import annotations

import dataclasses
import logging
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.security import Principal
from app.core.tenancy import current_tenant
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import ApiKey, User

logger = logging.getLogger(__name__)

AUTH_SOURCE_OIDC = "oidc"
AUTH_SOURCE_API_KEY = "api_key"
AUTH_SOURCE_LOCAL = "local"


def subject_for_api_key(key_id: str) -> str:
    """密钥自动建档用的 subject。"""
    return f"{AUTH_SOURCE_API_KEY}:{key_id}"


def subject_for_oidc(subject: str) -> str:
    """OIDC 身份用的 subject。传入裸 sub 或已带前缀的值都行。"""
    return subject if subject.startswith(f"{AUTH_SOURCE_OIDC}:") else f"{AUTH_SOURCE_OIDC}:{subject}"


def normalize_local_subject(subject: str | None) -> str:
    """管理员手工建人时的 subject 归一化：缺省随机，一律带 `local:` 前缀。

    前缀写死是有意的：手工建的人不该冒充 `oidc:<sub>`——否则一次 OIDC 登录
    就会落进这条手工记录里，身份来源就说不清了。
    """
    if not subject:
        return f"{AUTH_SOURCE_LOCAL}:{uuid4().hex}"
    raw = subject.removeprefix(f"{AUTH_SOURCE_LOCAL}:")
    return f"{AUTH_SOURCE_LOCAL}:{raw}"


class UserService:
    """用户的建档与查询。"""

    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------

    def get(self, user_id: str) -> User | None:
        """按 id 取人。`User` 受租户过滤保护：别的租户的人取不到。"""
        if not user_id:
            return None
        return self._db.get(User, user_id)

    def get_by_subject(self, subject: str, tenant_id: str | None = None) -> User | None:
        """按 subject 取人。

        传 `tenant_id` 是为了「为别的租户建密钥」这类场景：那时租户上下文
        还没切过去，必须显式按目标租户查，并显式声明跨租户读。
        """
        statement = select(User).where(User.subject == subject)
        if tenant_id:
            statement = statement.where(User.tenant_id == tenant_id).execution_options(
                **{INCLUDE_ALL_TENANTS: True}
            )
        return self._db.scalar(statement)

    def get_in_tenant(self, user_id: str, tenant_id: str) -> User | None:
        """按 id 取人，并确认它在**指定租户**内。"""
        if not user_id:
            return None
        return self._db.scalar(
            select(User)
            .where(User.id == user_id, User.tenant_id == tenant_id)
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        )

    def list_for_tenant(
        self, tenant_id: str | None = None, *, cross_tenant: bool = False
    ) -> list[User]:
        """列出租户里的人。

        `cross_tenant=True` 用于平台超管跨租户读——这是**唯一**绕过租户过滤的
        地方，且必须显式声明（见 `app/db/tenancy.py` 的模块说明）。
        """
        statement = select(User).order_by(User.created_at, User.id)
        if not cross_tenant:
            statement = statement.where(User.tenant_id == (tenant_id or current_tenant()))
        else:
            if tenant_id:
                statement = statement.where(User.tenant_id == tenant_id)
            statement = statement.execution_options(**{INCLUDE_ALL_TENANTS: True})
        return list(self._db.scalars(statement).all())

    def api_keys_for(self, user_id: str, *, cross_tenant: bool = False) -> list[ApiKey]:
        """某个人名下的密钥（用于「这把密钥绑到了谁」的可观测性）。"""
        statement = (
            select(ApiKey)
            .where(ApiKey.user_id == user_id)
            .order_by(ApiKey.created_at, ApiKey.id)
        )
        if cross_tenant:
            statement = statement.execution_options(**{INCLUDE_ALL_TENANTS: True})
        return list(self._db.scalars(statement).all())

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------

    def get_or_create(
        self,
        *,
        subject: str,
        display_name: str = "",
        auth_source: str = AUTH_SOURCE_LOCAL,
        tenant_id: str | None = None,
        email: str | None = None,
    ) -> User:
        """按 subject 取人，没有就建档。

        同一个 subject 反复登录必须落到**同一条**记录上——否则同一个人
        每次登录都像新用户，偏好也就跟着丢。

        `email` 只在**空的时候**补：邀请流程靠邮箱认领身份（认领完就该把邮箱
        记下来），但已有邮箱的人不该被后来的登录悄悄改掉。
        """
        existing = self.get_by_subject(subject, tenant_id)
        if existing is not None:
            if email and not existing.email:
                existing.email = email
            return existing

        user = User(
            subject=subject,
            display_name=display_name or subject,
            auth_source=auth_source,
            tenant_id=tenant_id or current_tenant(),
            email=email or None,
        )
        self._db.add(user)
        try:
            self._db.flush()
        except IntegrityError:
            # 并发请求同时建档：唯一约束挡住了其中一个，回读已存在的那条。
            self._db.rollback()
            existing = self.get_by_subject(subject, tenant_id)
            if existing is None:
                raise
            if email and not existing.email:
                existing.email = email
            return existing
        return user

    def create_local(
        self,
        *,
        display_name: str,
        subject: str | None = None,
        email: str | None = None,
    ) -> User:
        """管理员手工建一个人（`local:` 来源）。"""
        normalized = normalize_local_subject(subject)
        if self.get_by_subject(normalized) is not None:
            raise AppError(
                ErrorCode.CONFLICT,
                f"用户 {normalized} 已存在",
                status_code=409,
            )
        user = User(
            subject=normalized,
            display_name=display_name,
            auth_source=AUTH_SOURCE_LOCAL,
            email=email or None,
        )
        self._db.add(user)
        try:
            self._db.flush()
        except IntegrityError as exc:
            self._db.rollback()
            raise AppError(
                ErrorCode.CONFLICT,
                f"用户 {normalized} 已存在",
                status_code=409,
            ) from exc
        return user

    def resolve_api_key_user(
        self,
        *,
        key_id: str,
        user_id: str,
        display_name: str,
    ) -> User:
        """API Key 模式下的「取或建人」，并把密钥回写到这个人名下。

        密钥上没绑人（老数据 / 引导密钥）就按 `api_key:<key_id>` 自动建档——
        这样**每把密钥背后都有一个人**，偏好才有归属。
        """
        if user_id:
            existing = self.get(user_id)
            if existing is not None:
                return existing
            # 绑的人被删了：给这把密钥重新建档，别让请求 500。

        user = self.get_or_create(
            subject=subject_for_api_key(key_id),
            display_name=display_name,
            auth_source=AUTH_SOURCE_API_KEY,
        )
        key = self._db.get(ApiKey, key_id)
        if key is not None and key.user_id != user.id:
            key.user_id = user.id
            self._db.flush()
            logger.info(
                "api key bound to user",
                extra={"fields": {"key_id": key_id, "user_id": user.id}},
            )
        return user


def resolve_principal_user(db: Session, principal: Principal) -> Principal:
    """把一次请求的身份解析到具体的**人**，返回带 `user_id` 的新 Principal。

    必须在 `set_tenant()` **之后**调用：查人、查密钥都受租户过滤保护，
    租户上下文不对就会查错租户。

    - API Key 模式：密钥上绑了谁就是谁；没绑（老数据 / 引导密钥）就按
      `api_key:<key_id>` 自动建档并回写绑定。
    - OIDC 模式：按 `oidc:<sub>` 取或建——同一个人两次登录必须是同一条记录。
    - 匿名（认证关闭的本地开发）：按 `local:anonymous` 建一个本地人，
      这样偏好接口在开发模式下也能用。
    """
    service = UserService(db)

    if principal.auth_method == "password":
        user = service.get(principal.user_id)
        if user is None:
            raise AppError(ErrorCode.UNAUTHORIZED, "登录用户不存在或已停用", status_code=401)
    elif principal.auth_method == AUTH_SOURCE_OIDC:
        subject = subject_for_oidc(principal.key_id)
        user = service.get_or_create(
            subject=subject,
            display_name=principal.name,
            auth_source=AUTH_SOURCE_OIDC,
            # IdP 给了 email claim 就记下来：邀请流程按邮箱认领身份，
            # 没有它就没法用邀请把这个人拉进租户（见 services/identity/membership_invitations.py）。
            email=principal.email,
        )
    elif principal.auth_method == AUTH_SOURCE_API_KEY:
        user = service.resolve_api_key_user(
            key_id=principal.key_id,
            user_id=principal.user_id,
            display_name=principal.name,
        )
    else:
        user = service.get_or_create(
            subject=f"{AUTH_SOURCE_LOCAL}:{principal.key_id}",
            display_name=principal.name,
            auth_source=AUTH_SOURCE_LOCAL,
        )

    if not user.id:
        raise AppError(ErrorCode.INTERNAL_ERROR, "无法解析用户身份", status_code=500)
    return dataclasses.replace(principal, user_id=user.id)
