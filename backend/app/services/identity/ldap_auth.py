"""LDAP 登录：直接对目录做 bind，不保存目录密码。

- 只支持**直接 bind**（`LDAP_USER_DN_TEMPLATE`，如 `uid={username},ou=people,...`）。
  不做「先服务账号搜索再 bind」——那需要额外一组高权限凭据，
  对自托管场景是更大的攻击面。
- 成功之后读一次自己的条目（mail / cn），读不到就用用户名兜底：
  **属性只用于展示，不参与认证**。
- `ldap3` 是**可选依赖**：没装时返回 503 并说清楚装什么，而不是导入期就崩。
"""

from __future__ import annotations

import contextlib
import logging
from functools import partial
from importlib import import_module
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import ROLES
from app.models.entities import Membership, PasswordSession, User
from app.services.identity.password_auth import issue_session
from app.services.identity.users import UserService

_load_ldap3 = partial(import_module, "ldap3")


AUTH_SOURCE_LDAP = "ldap"
logger = logging.getLogger(__name__)
LDAP_ATTR_MAIL = "mail"
LDAP_ATTR_CN = "cn"


def enabled() -> bool:
    return bool(settings.ldap_enabled)


def require_enabled() -> None:
    if not enabled():
        raise AppError(ErrorCode.NOT_FOUND, "LDAP 登录未启用", status_code=404)
    missing = [
        name
        for name, value in (
            ("LDAP_URL", settings.ldap_url),
            ("LDAP_USER_DN_TEMPLATE", settings.ldap_user_dn_template),
        )
        if not (value or "").strip()
    ]
    if missing:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"LDAP 登录缺少配置：{', '.join(missing)}",
            status_code=503,
        )
    if "{username}" not in settings.ldap_user_dn_template:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "LDAP_USER_DN_TEMPLATE 必须包含 {username} 占位符",
            status_code=503,
        )


def _import_ldap():
    """单独一层，测试可以替换它注入假客户端。"""
    try:
        ldap3 = _load_ldap3()
    except ImportError as exc:  # pragma: no cover - 依赖缺失路径
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "LDAP 登录需要安装 ldap3（pip install 'ldap3>=2.9'）",
            status_code=503,
        ) from exc
    return ldap3


def _escape_dn(ldap3: Any, value: str) -> str:
    escape = getattr(getattr(ldap3, "utils", None), "dn", None)
    escaper = getattr(escape, "escape_rdn", None)
    if callable(escaper):  # pragma: no branch - ldap3 正常都有
        return str(escaper(value))
    # 兜底：至少挡掉会改变 DN 结构的字符
    return value.replace("\\", "\\\\").replace(",", "\\,").replace("+", "\\+")


def authenticate(*, username: str, password: str) -> dict[str, str]:
    """对目录做一次 bind；成功返回身份字段，失败统一 401。"""
    require_enabled()
    login = (username or "").strip()
    if not login or not password:
        raise AppError(ErrorCode.UNAUTHORIZED, "用户名或密码不正确", status_code=401)

    ldap3 = _import_ldap()
    dn = settings.ldap_user_dn_template.format(username=_escape_dn(ldap3, login))
    timeout = max(1.0, float(settings.ldap_timeout_seconds))
    server = ldap3.Server(settings.ldap_url, get_info=getattr(ldap3, "NONE", None), connect_timeout=timeout)
    try:
        connection = ldap3.Connection(
            server,
            user=dn,
            password=password,
            receive_timeout=timeout,
            auto_bind=True,
        )
    except Exception as exc:
        raise AppError(ErrorCode.UNAUTHORIZED, "用户名或密码不正确", status_code=401) from exc

    email = ""
    display_name = login
    try:
        connection.search(
            dn,
            "(objectClass=*)",
            search_scope=getattr(ldap3, "BASE", None),
            attributes=[LDAP_ATTR_MAIL, LDAP_ATTR_CN],
        )
        entries = getattr(connection, "response", None) or []
        if entries:
            attributes = (entries[0].get("attributes") or {}) if isinstance(entries[0], dict) else {}
            raw_mail = attributes.get(LDAP_ATTR_MAIL)
            raw_cn = attributes.get(LDAP_ATTR_CN)
            if isinstance(raw_mail, list):
                raw_mail = raw_mail[0] if raw_mail else ""
            if isinstance(raw_cn, list):
                raw_cn = raw_cn[0] if raw_cn else ""
            email = str(raw_mail or "")
            display_name = str(raw_cn or login)
    except Exception as exc:
        logger.warning(
            "LDAP profile lookup failed; using login as display name",
            extra={"fields": {"error_type": type(exc).__name__}},
        )
    finally:
        with contextlib.suppress(Exception):
            connection.unbind()

    return {
        "subject": f"{AUTH_SOURCE_LDAP}:{login.lower()}",
        "email": email,
        "display_name": display_name,
    }


def ensure_membership(db: Session, user: User) -> Membership:
    membership = db.scalar(
        select(Membership).where(Membership.subject == user.subject, Membership.tenant_id == user.tenant_id)
    )
    if membership is not None:
        return membership
    role = settings.ldap_default_role if settings.ldap_default_role in ROLES else "viewer"
    membership = Membership(subject=user.subject, role=role, tenant_id=user.tenant_id)
    db.add(membership)
    db.flush()
    return membership


def login(db: Session, *, username: str, password: str) -> tuple[User, str, PasswordSession]:
    claims = authenticate(username=username, password=password)
    user = UserService(db).get_or_create(
        subject=claims["subject"],
        display_name=claims["display_name"],
        auth_source=AUTH_SOURCE_LDAP,
    )
    ensure_membership(db, user)
    raw, session = issue_session(db, user)
    db.flush()
    return user, raw, session


__all__ = ["AUTH_SOURCE_LDAP", "authenticate", "enabled", "login", "require_enabled"]
