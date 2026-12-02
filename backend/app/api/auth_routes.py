"""API Key 与用户（人）的管理。全部端点都要求 write:keys / write:members 权限（即仅 admin）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import principal_actor, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, WRITE_KEYS, WRITE_MEMBERS, Principal
from app.db.session import get_db
from app.schemas.dto import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyRead,
    ApiKeyUpdate,
    ErrorEnvelope,
    Page,
    UserCreate,
    UserRead,
)
from app.services.api_keys import ApiKeyService
from app.services.audit import AuditService
from app.services.users import UserService

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

_ERRORS = {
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
    return Page[ApiKeyRead](items=items, total=total, limit=limit, offset=offset)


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
        display_name=payload.display_name, subject=payload.subject
    )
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
