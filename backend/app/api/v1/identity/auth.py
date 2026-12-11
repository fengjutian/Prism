"""API Key 与用户（人）的管理。全部端点都要求 write:keys / write:members 权限（即仅 admin）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import principal_actor, require_permission
from app.core import cookie_session
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_KEYS, WRITE_MEMBERS, Principal
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import get_db
from app.schemas.dto import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyRead,
    ApiKeyUpdate,
    ErrorEnvelope,
    Page,
    PasswordLogin,
    PasswordLoginResult,
    PasswordSet,
    UserCreate,
    UserRead,
    as_read,
)
from app.services.audit.service import AuditService
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.password_auth import PasswordAuthService
from app.services.identity.users import UserService

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    409: {"model": ErrorEnvelope, "description": "资源冲突"},
}

router = APIRouter(prefix="/api/v1", tags=["auth"])


@router.post(
    "/api-keys",
    response_model=ApiKeyCreated,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_api_key(
    payload: ApiKeyCreate,
    principal: Principal = Depends(require_permission(WRITE_KEYS)),
    db: Session = Depends(get_db),
):
    # 给别的租户签密钥，等于在那个租户里获得同角色身份——只有平台超管能这么做
    # （与 `require_platform_admin` 同一口径：flag 与 role 两条都要满足）。
    # 其他身份一律回「租户不存在」：不能把 403/404 的差异变成租户 ID 存在性探测。
    if (
        payload.tenant_id is not None
        and payload.tenant_id != principal.tenant_id
        and not (principal.platform_admin and principal.role == "admin")
    ):
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"租户 {payload.tenant_id} 不存在，请先创建租户",
            status_code=404,
        )
    record, raw = ApiKeyService(db).create(
        name=payload.name,
        role=payload.role,
        tenant_id=payload.tenant_id,
        user_id=payload.user_id,
    )
    AuditService(db).record(
        action="apikey.create",
        actor=principal_actor(principal),
        resource=f"apikey:{record.key_prefix}",
        decision="allow",
        reason=f"创建 {payload.role} 角色密钥",
        detail={"role": payload.role, "key_id": record.id, "user_id": record.user_id},
    )
    db.commit()
    # 明文只在这个响应里出现一次，之后无法再取回。
    return ApiKeyCreated(**ApiKeyRead.model_validate(record).model_dump(), api_key=raw)


@router.get("/api-keys", response_model=Page[ApiKeyRead], responses=_ERRORS)
def list_api_keys(
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    _principal: Principal = Depends(require_permission(WRITE_KEYS)),
    db: Session = Depends(get_db),
):
    items, total = ApiKeyService(db).list_all(limit=limit, offset=offset)
    return Page[ApiKeyRead](items=as_read(ApiKeyRead, items), total=total, limit=limit, offset=offset)


@router.patch("/api-keys/{key_id}", response_model=ApiKeyRead, responses=_ERRORS)
def update_api_key(
    key_id: str,
    payload: ApiKeyUpdate,
    principal: Principal = Depends(require_permission(WRITE_KEYS)),
    db: Session = Depends(get_db),
):
    """启停密钥，或把密钥改绑到另一个**已存在**的人。

    改绑后偏好跟着人走：绑定到谁，这把密钥登录看到的就是谁的偏好。
    只有 admin（write:keys）能改绑，普通成员碰不到别人的密钥。
    """
    if payload.enabled is None and payload.user_id is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "没有可更新的字段（当前仅支持 enabled 与 user_id）",
            status_code=422,
        )

    service = ApiKeyService(db)
    record = service.get(key_id)
    detail: dict[str, object] = {"key_id": key_id}
    if payload.enabled is not None:
        service.set_enabled(key_id, payload.enabled)
        detail["enabled"] = payload.enabled
    if payload.user_id is not None:
        service.rebind_user(key_id, payload.user_id)
        detail["previous_user_id"] = record.user_id
        detail["user_id"] = payload.user_id

    AuditService(db).record(
        action="apikey.update",
        actor=principal_actor(principal),
        resource=f"apikey:{record.key_prefix}",
        decision="allow" if record.enabled else "deny",
        reason="更新密钥",
        detail=detail,
    )
    db.commit()
    return record


@router.get("/users", response_model=list[UserRead], responses=_ERRORS)
def list_users(
    _principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    """当前租户里的人。

    这是**按人**的视角：同一个人名下的多把密钥在这里只出现一次。
    """
    return UserService(db).list_for_tenant()


@router.post(
    "/users",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_user(
    payload: UserCreate,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    """手工建一个人（`local:` 来源），之后可以把多把密钥绑到他名下。

    绑密钥有两种做法：建密钥时带 `user_id`，或事后 PATCH 改绑。
    """
    user = UserService(db).create_local(
        display_name=payload.display_name,
        subject=payload.subject,
        # 邮箱是邀请流程认领身份的依据：登记了邮箱，这个人才能被邀请拉进租户。
        email=payload.email,
    )
    if payload.password:
        PasswordAuthService(db).set_password(user, payload.password)
    AuditService(db).record(
        action="user.create",
        actor=principal_actor(principal),
        resource=f"user:{user.subject}",
        decision="allow",
        reason="创建用户",
        detail={"user_id": user.id, "subject": user.subject},
    )
    db.commit()
    db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# 用户名密码登录
# ---------------------------------------------------------------------------


@router.post("/auth/password/login", response_model=PasswordLoginResult, responses=_ERRORS)
def password_login(
    payload: PasswordLogin,
    response: Response,
    db: Session = Depends(get_db),
):
    """用本地账号登录，返回会话令牌（`sess_...`）。

    登录本身不需要凭据；密码校验失败统一返回 401，不区分「用户不存在」与「密码错误」。

    开了 `COOKIE_SESSION_ENABLED` 时**额外**种两个 cookie：
    会话 cookie（HttpOnly，JS 读不到）与 CSRF token cookie（**不是** HttpOnly，
    前端要读它放进 `X-CSRF-Token` 头）。响应体里的 `access_token` **照旧保留**——
    现有前端测试与外部脚本不破。
    """
    raw, session, user = PasswordAuthService(db).login(username=payload.username, password=payload.password)
    tenant_token = set_tenant(user.tenant_id)
    try:
        AuditService(db).record(
            action="auth.password_login",
            actor=f"user:{user.subject}",
            resource="session",
            decision="allow",
            reason="密码登录",
            detail={"session_id": session.id, "user_id": user.id},
        )
        db.commit()
    finally:
        reset_tenant(tenant_token)
    if cookie_session.cookie_enabled():
        cookie_session.set_session_cookies(response, session_token=raw, csrf_token=cookie_session.new_csrf_token())
    return PasswordLoginResult(access_token=raw, token_type="bearer", expires_at=session.expires_at)


@router.post("/auth/password/logout", status_code=status.HTTP_204_NO_CONTENT)
def password_logout(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """吊销当前密码会话；令牌已失效时也返回 204，方便前端无脑清理。

    凭据来源的头优先，其次是 cookie（cookie 会话模式下浏览器不会带
    Authorization 头）。
    """
    raw = ""
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:].strip()
    if not raw and cookie_session.cookie_enabled():
        raw = (request.cookies.get(cookie_session.SESSION_COOKIE_NAME) or "").strip()
    if raw:
        PasswordAuthService(db).revoke(raw)
    if cookie_session.cookie_enabled():
        cookie_session.clear_session_cookies(response)
    return None


@router.post(
    "/users/{user_id}/password",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=_ERRORS,
)
def set_user_password(
    user_id: str,
    payload: PasswordSet,
    principal: Principal = Depends(require_permission(WRITE_MEMBERS)),
    db: Session = Depends(get_db),
):
    """管理员给某个用户设置/重置密码。"""
    user = UserService(db).get(user_id)
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND, "用户不存在", status_code=404)
    PasswordAuthService(db).set_password(user, payload.password)
    AuditService(db).record(
        action="user.password_set",
        actor=principal_actor(principal),
        resource=f"user:{user.subject}",
        decision="allow",
        reason="设置登录密码",
        detail={"user_id": user.id},
    )
    db.commit()
    return None
