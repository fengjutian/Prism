"""用户名密码登录与会话令牌。

与会话（session）相关的取舍：

- 不引入 JWT 密钥：数据库里存 token 摘要，退出登录就能立即失效；
- token 走 `sess_` 前缀，和 API Key / OIDC JWT 在 `deps` 里分流；
- 密码用 scrypt 慢哈希，用户不存在时也跑一次，避免时间侧信道暴露用户名。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.secret_files import resolve_bootstrap_admin_password
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant
from app.db.sqlite_writer import touch_password_session_last_used
from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import Membership, PasswordSession, User

logger = logging.getLogger(__name__)

LOCAL_PREFIX = "local:"

# 「最后使用时间」的写入节流：认证是每个请求都要走的热路径，不该每次都拿写锁。
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)


def normalize_username(username: str) -> str:
    """用户名统一落成 `local:<name>`；也接受已经带前缀的写法。"""
    raw = username.strip()
    if not raw:
        return ""
    return raw if raw.startswith(LOCAL_PREFIX) else f"{LOCAL_PREFIX}{raw}"


def issue_session(db: Session, user: User) -> tuple[str, PasswordSession]:
    """给一个已通过验证的人签发会话令牌（密码 / OAuth / LDAP 共用）。"""
    raw = generate_session_token()
    session = PasswordSession(
        user_id=user.id,
        token_hash=hash_session_token(raw),
        expires_at=datetime.now(UTC) + timedelta(hours=settings.password_session_hours),
        tenant_id=user.tenant_id,
    )
    db.add(session)
    db.flush()
    return raw, session


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _find_user(db: Session, subject: str) -> User | None:
    """跨租户按 subject 找人。

    用户名当前不保证全局唯一；优先默认租户，其次按 id 稳定取第一条。
    多租户部署应把账号建在默认租户，或用 OIDC 的 tenant claim。
    """
    statement = (
        select(User)
        .where(User.subject == subject)
        .order_by(User.tenant_id == DEFAULT_TENANT, User.created_at, User.id)
        .limit(1)
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    )
    return db.scalar(statement)


class PasswordAuthService:
    def __init__(self, db: Session) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # 登录 / 会话
    # ------------------------------------------------------------------

    def login(self, *, username: str, password: str) -> tuple[str, PasswordSession, User]:
        subject = normalize_username(username)
        user = _find_user(self._db, subject) if subject else None
        stored = user.password_hash if user is not None else None
        # 用户不存在也验一次 dummy，避免响应时间泄露账号是否存在。
        ok = verify_password(password, stored or DUMMY_PASSWORD_HASH)
        if user is None or not stored or not ok:
            raise AppError(ErrorCode.UNAUTHORIZED, "用户名或密码不正确", status_code=401)

        raw, session = issue_session(self._db, user)
        return raw, session, user

    def authenticate(self, raw: str) -> tuple[User, PasswordSession] | None:
        token_hash = hash_session_token(raw)
        session = self._db.scalar(
            select(PasswordSession)
            .where(PasswordSession.token_hash == token_hash)
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        if session is None:
            return None
        now = datetime.now(UTC)
        if _as_utc(session.expires_at) <= now:
            self._db.delete(session)
            self._db.commit()
            return None
        user = self._db.scalar(
            select(User).where(User.id == session.user_id).execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        # OAuth / LDAP 用户没有密码：会话令牌本身就是「已通过身份验证」的证明。
        if user is None:
            return None
        # 不是每个请求都写 last_used_at。
        #
        # SQLite 只有**一个写者**：认证时抢写锁会和工作区的所有写入（运行事件、
        # 审计）排同一条队，一个页面并发发几个请求就会互相等，最坏撞上
        # busy_timeout 变成 500。5 分钟粒度足够表达「最近用过」，却让绝大多数
        # 请求的认证退回纯读。
        last_used = _as_utc(session.last_used_at) if session.last_used_at else None
        if last_used is None or now - last_used >= LAST_USED_WRITE_INTERVAL:
            if settings.is_sqlite:
                try:
                    touch_password_session_last_used(session.id, now)
                except Exception:
                    # This timestamp is telemetry. Authentication must stay available even if the optional writer
                    # itself is misconfigured or shutting down.
                    logger.warning("Failed to update password session heartbeat", exc_info=True)
            else:
                session.last_used_at = now
                self._db.commit()
        return user, session

    def revoke(self, raw: str) -> bool:
        token_hash = hash_session_token(raw)
        session = self._db.scalar(
            select(PasswordSession)
            .where(PasswordSession.token_hash == token_hash)
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        if session is None:
            return False
        self._db.delete(session)
        self._db.commit()
        return True

    # ------------------------------------------------------------------
    # 密码维护
    # ------------------------------------------------------------------

    def set_password(self, user: User, password: str) -> None:
        if len(password) < 8:
            raise AppError(ErrorCode.VALIDATION_ERROR, "密码至少 8 位", status_code=422)
        user.password_hash = hash_password(password)
        self._db.flush()

    def ensure_bootstrap_admin(self) -> None:
        """按环境变量创建初始管理员账号。

        `BOOTSTRAP_ADMIN_PASSWORD` **默认为空** → 不建号 →
        进台走「首启向导」（`POST /api/v1/setup/admin`）或 bootstrap admin key。
        显式配置时（形如 `BOOTSTRAP_ADMIN_PASSWORD=admin`）账号已存在就只补
        平台超管标记与 admin membership，**不覆盖已有密码**——
        否则每次重启都会把用户改过的密码重置回环境变量。

        口令既可以直接来自环境变量，也可以来自 `BOOTSTRAP_ADMIN_PASSWORD_FILE`
        挂载的文件（见 `core/secret_files.py`）；解析在这一步做，所以配置错误
        会在启动建号时立刻炸掉，而不是等第一次登录。
        """
        password = resolve_bootstrap_admin_password()
        if not password:
            return

        token = set_tenant(DEFAULT_TENANT)
        try:
            username = settings.bootstrap_admin_username.strip() or "admin"
            subject = normalize_username(username)
            user = _find_user(self._db, subject)
            if user is None:
                user = User(
                    subject=subject,
                    display_name=username,
                    auth_source="local",
                    tenant_id=DEFAULT_TENANT,
                    password_hash=hash_password(password),
                    is_platform_admin=True,
                )
                self._db.add(user)
                self._db.flush()
            else:
                if not user.password_hash:
                    user.password_hash = hash_password(password)
                user.is_platform_admin = True
                user.display_name = user.display_name or username

            membership = self._db.scalar(
                select(Membership).where(
                    Membership.subject == subject,
                    Membership.tenant_id == DEFAULT_TENANT,
                )
            )
            if membership is None:
                self._db.add(Membership(subject=subject, role="admin", tenant_id=DEFAULT_TENANT))
            else:
                membership.role = "admin"
            self._db.commit()
            if password == "admin":
                logger.warning(
                    "引导管理员使用默认密码 admin，请登录后尽快修改",
                    extra={"fields": {"warning": "default_password", "username": subject}},
                )
            logger.warning(
                "已按 BOOTSTRAP_ADMIN_PASSWORD 创建/更新初始管理员账号",
                extra={"fields": {"username": subject}},
            )
        finally:
            reset_tenant(token)

    def login_payload(self, session: PasswordSession, user: User) -> dict[str, Any]:
        return {
            "expires_at": session.expires_at,
            "user": {
                "id": user.id,
                "subject": user.subject,
                "display_name": user.display_name,
            },
        }

    # ------------------------------------------------------------------
    # 首启向导
    # ------------------------------------------------------------------

    def is_initialized(self) -> bool:
        """系统是否已初始化。

        判据：**存在 admin Membership**——
        与 `ensure_bootstrap_admin()` 的判定保持一致：
        配了 `BOOTSTRAP_ADMIN_PASSWORD` 就会建出 admin membership，
        于是向导自动关闭；没配就用向导当场设一个。

        跨租户看：平台超管可能建在别的租户里。
        """
        count = self._db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.role == "admin")
            .execution_options(**{INCLUDE_ALL_TENANTS: True})
        )
        return (count or 0) > 0

    def create_initial_admin(
        self,
        *,
        username: str,
        password: str,
    ) -> tuple[str, PasswordSession, User]:
        """设置初始管理员，并直接返回一个可用的会话。

        ⚠️ **调用方必须先判 `is_initialized()`**——
        这是免认证端点，少判一次就是未授权提权。

        ⚠️ **调用方必须已把租户上下文切到默认租户**：
        用户、成员关系、会话都是租户作用域的行，
        写到别的租户去就等于建了一个进不去的账号。
        """
        if len(password) < 8:
            raise AppError(ErrorCode.VALIDATION_ERROR, "密码至少 8 位", status_code=422)
        subject = normalize_username(username)
        if not subject:
            raise AppError(ErrorCode.VALIDATION_ERROR, "用户名不能为空", status_code=422)

        user = _find_user(self._db, subject)
        if user is None:
            user = User(
                subject=subject,
                display_name=username.strip() or "admin",
                auth_source="local",
                tenant_id=DEFAULT_TENANT,
                password_hash=hash_password(password),
                is_platform_admin=True,
            )
            self._db.add(user)
            self._db.flush()
        else:
            # 账号已存在（可能只建过没设密码）：把密码设掉并补上超管标记。
            user.password_hash = hash_password(password)
            user.is_platform_admin = True
            self._db.flush()

        membership = self._db.scalar(
            select(Membership).where(
                Membership.subject == subject,
                Membership.tenant_id == DEFAULT_TENANT,
            )
        )
        if membership is None:
            self._db.add(Membership(subject=subject, role="admin", tenant_id=DEFAULT_TENANT))
        else:
            membership.role = "admin"

        raw = generate_session_token()
        session = PasswordSession(
            user_id=user.id,
            token_hash=hash_session_token(raw),
            expires_at=datetime.now(UTC) + timedelta(hours=settings.password_session_hours),
            tenant_id=DEFAULT_TENANT,
        )
        self._db.add(session)
        self._db.flush()
        return raw, session, user
