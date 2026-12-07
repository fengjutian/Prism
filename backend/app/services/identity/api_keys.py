"""API Key 的创建、校验与首次启动引导。"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.security import (
    ROLES,
    Principal,
    generate_api_key,
    hash_api_key,
    key_prefix,
    principal_for,
)
from app.core.tenancy import current_tenant
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import ApiKey, Tenant, now_utc
from app.services.identity.users import AUTH_SOURCE_API_KEY, UserService, subject_for_api_key

logger = logging.getLogger(__name__)

# 与 PasswordAuthService 同一套节流：认证是热路径，没必要每个请求都写一次库。
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class ApiKeyService:
    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # 创建与校验
    # ------------------------------------------------------------------

    def create(
        self,
        *,
        name: str,
        role: str,
        tenant_id: str | None = None,
        user_id: str | None = None,
    ) -> tuple[ApiKey, str]:
        """创建密钥并返回 (记录, 明文)。明文只在此刻可见。

        `user_id` 指定这把密钥代表**谁**（绑定到已存在的人）；不给就自动建一个
        `api_key:<key_id>` 的人档案并绑定——这样每把密钥背后都有一个人，
        偏好才有归属。
        """
        if role not in ROLES:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"未知角色 {role}", status_code=422)
        # name 是全局唯一约束，因此查重也必须跨租户，否则会漏判并撞库变成 500
        if (
            self._db.scalar(
                select(ApiKey).where(ApiKey.name == name).execution_options(**{INCLUDE_ALL_TENANTS: True})
            )
            is not None
        ):
            raise AppError(ErrorCode.CONFLICT, f"API Key 名称 {name} 已存在", status_code=409)

        raw = generate_api_key()
        target_tenant = tenant_id or current_tenant()
        if self._db.get(Tenant, target_tenant) is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"租户 {target_tenant} 不存在，请先创建租户",
                status_code=404,
            )

        # 先定 id：自动建档的 subject 要用它（api_key:<key_id>）。
        key_id = str(uuid4())
        users = UserService(self._db)
        if user_id:
            user = users.get_in_tenant(user_id, target_tenant)
            if user is None:
                raise AppError(
                    ErrorCode.NOT_FOUND,
                    f"用户 {user_id} 不存在于租户 {target_tenant}",
                    status_code=404,
                )
        else:
            user = users.get_or_create(
                subject=subject_for_api_key(key_id),
                display_name=name,
                auth_source=AUTH_SOURCE_API_KEY,
                tenant_id=target_tenant,
            )

        record = ApiKey(
            id=key_id,
            name=name,
            key_prefix=key_prefix(raw),
            key_hash=hash_api_key(raw),
            role=role,
            enabled=True,
            user_id=user.id,
            tenant_id=target_tenant,
        )
        self._db.add(record)
        self._db.commit()
        self._db.refresh(record)
        return record, raw

    def authenticate(self, raw: str) -> Principal | None:
        # 认证发生在知道租户之前，必须跨租户按哈希查找——
        # 这是唯一需要绕过租户过滤的读，因此显式标注 execution option。
        record = self._db.scalar(
            select(ApiKey)
            .where(ApiKey.key_hash == hash_api_key(raw))
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        if record is None or not record.enabled:
            return None

        # 节流：5 分钟内已经写过就不再拿写锁。
        now = now_utc()
        last_used = _as_utc(record.last_used_at) if record.last_used_at else None
        if last_used is None or now - last_used >= LAST_USED_WRITE_INTERVAL:
            record.last_used_at = now
            self._db.commit()
        return principal_for(
            key_id=record.id,
            name=record.name,
            role=record.role,
            tenant_id=record.tenant_id,
            platform_admin=bool(record.is_platform_admin),
            # 密钥绑的人。空串表示这把密钥还没建档（老数据 / 引导密钥），
            # 由 deps 在租户上下文就绪后补建。
            user_id=record.user_id or "",
        )

    # ------------------------------------------------------------------
    # 管理
    # ------------------------------------------------------------------

    def list_all(self, *, limit: int, offset: int) -> tuple[list[ApiKey], int]:
        total = self._db.scalar(select(func.count()).select_from(ApiKey)) or 0
        items = self._db.scalars(
            select(ApiKey).order_by(ApiKey.created_at.desc(), ApiKey.id).limit(limit).offset(offset)
        ).all()
        return list(items), total

    def get(self, key_id: str) -> ApiKey:
        """按 id 取密钥。跨租户取不到（租户过滤由 ORM 施加）。"""
        record = self._db.get(ApiKey, key_id)
        if record is None:
            raise AppError(ErrorCode.NOT_FOUND, "API Key not found", status_code=404)
        return record

    def set_enabled(self, key_id: str, enabled: bool) -> ApiKey:
        record = self.get(key_id)
        if not enabled:
            self._ensure_not_last_admin(record)
        record.enabled = enabled
        self._db.commit()
        self._db.refresh(record)
        return record

    def rebind_user(self, key_id: str, user_id: str, *, tenant_id: str | None = None) -> ApiKey:
        """把密钥改绑到另一个**已存在**的人。

        偏好跟着人走：改绑之后，这把密钥登录看到的就是那个人的偏好。
        只能绑到**同一个租户**里的人——跨租户改绑等于跨租户搬数据。

        `tenant_id` 只给平台超管用（跨租户改绑）：这时必须显式声明绕过租户过滤，
        并**同时**显式限定租户，不能变成「任意租户任意密钥」。
        """
        record = self._get_for_update(key_id, tenant_id)
        user = UserService(self._db).get_in_tenant(user_id, record.tenant_id)
        if user is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"用户 {user_id} 不存在于租户 {record.tenant_id}",
                status_code=404,
            )
        record.user_id = user.id
        self._db.commit()
        self._db.refresh(record)
        return record

    def _get_for_update(self, key_id: str, tenant_id: str | None) -> ApiKey:
        """取待改的密钥。给了 tenant_id 就是平台超管跨租户操作。"""
        if tenant_id is None:
            # 租户过滤生效：调用者只能改自己租户里的密钥。
            return self.get(key_id)
        record = self._db.scalar(
            select(ApiKey)
            .where(ApiKey.id == key_id, ApiKey.tenant_id == tenant_id)
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        if record is None:
            raise AppError(ErrorCode.NOT_FOUND, "API Key not found", status_code=404)
        return record

    def _ensure_not_last_admin(self, record: ApiKey) -> None:
        """防止把最后一个启用的 admin 密钥停用，导致谁也进不来。"""
        if record.role != "admin":
            return
        others = self._db.scalars(
            select(ApiKey).where(
                ApiKey.role == "admin",
                ApiKey.enabled.is_(True),
                ApiKey.id != record.id,
            )
        ).all()
        if not others:
            raise AppError(
                ErrorCode.CONFLICT,
                "不能停用最后一个可用的 admin 密钥",
                status_code=409,
            )

    # ------------------------------------------------------------------
    # 引导
    # ------------------------------------------------------------------

    def ensure_bootstrap_admin(self, bootstrap: str) -> str | None:
        """确保存在一个 admin 密钥。

        返回明文表示「刚刚自动生成了，需要打印一次」；返回 None 表示无需告知。
        """
        if bootstrap:
            if self._db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(bootstrap))) is None:
                self._db.add(
                    self._bootstrap_key_record(
                        name=f"bootstrap-admin-{key_prefix(bootstrap)}",
                        raw=bootstrap,
                    )
                )
                self._db.commit()
            return None

        has_admin = self._db.scalar(select(ApiKey).where(ApiKey.role == "admin", ApiKey.enabled.is_(True)))
        if has_admin is not None:
            return None

        raw = generate_api_key()
        self._db.add(self._bootstrap_key_record(name=f"bootstrap-admin-{key_prefix(raw)}", raw=raw))
        self._db.commit()
        return raw

    def _bootstrap_key_record(self, *, name: str, raw: str) -> ApiKey:
        """引导密钥：连同它的「人」一起建档。

        引导密钥也要绑人，否则它是唯一一把「没有归属」的密钥，
        偏好会落到空 user 上。
        """
        key_id = str(uuid4())
        user = UserService(self._db).get_or_create(
            subject=subject_for_api_key(key_id),
            display_name=name,
            auth_source=AUTH_SOURCE_API_KEY,
        )
        return ApiKey(
            id=key_id,
            name=name,
            key_prefix=key_prefix(raw),
            key_hash=hash_api_key(raw),
            role="admin",
            enabled=True,
            user_id=user.id,
            is_platform_admin=True,
        )
