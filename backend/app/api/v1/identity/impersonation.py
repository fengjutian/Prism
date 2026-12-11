"""跨租户 impersonation 接口。

- 授权只能由**平台超管**创建（`platform_admin`，不是普通租户 admin）；
- `imp_` 令牌的使用在认证层解析，这里只负责创建 / 查看 / 撤销 / 结束；
- 所有动作都写审计，且 read_only 模式下的写请求在认证层就被 403。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy.orm import Session

from app.api.contracts import ResponsesSpec
from app.api.deps import _extract_key, get_db, get_principal, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.schemas.dto import ErrorEnvelope
from app.schemas.impersonation_dto import (
    ImpersonationCurrent,
    ImpersonationEndResult,
    ImpersonationGrantCreate,
    ImpersonationGrantCreated,
    ImpersonationGrantRead,
)
from app.schemas.impersonation_dto import (
    ImpersonationGrantRead as _GrantRead,
)
from app.services.identity import impersonation

_ERRORS: ResponsesSpec = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "需要平台超管"},
    404: {"model": ErrorEnvelope, "description": "授权不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法"},
}

router = APIRouter(prefix="/api/v1", tags=["impersonation"], dependencies=[Depends(get_principal)])


def _require_platform_admin(principal: Principal) -> None:
    # 与 `app.api.deps.require_platform_admin` 同一口径：flag 与 role 两条都要满足。
    # membership 只覆盖 role、保留 flag（services/identity/tenants.py），
    # 所以「被降级成 viewer 的平台超管」不能再借 flag 签发目标租户的 admin 令牌。
    if not (principal.platform_admin and principal.role == "admin"):
        raise AppError(ErrorCode.FORBIDDEN, "只有平台超管可以发起代操作", status_code=403)


def _read(grant) -> _GrantRead:
    return _GrantRead(
        id=grant.id,
        tenant_id=grant.tenant_id,
        grantor=grant.grantor,
        target_user=grant.target_user,
        reason=grant.reason,
        mode=grant.mode,
        expires_at=grant.expires_at,
        revoked_at=grant.revoked_at,
        created_at=grant.created_at,
    )


@router.post(
    "/impersonation/grants",
    response_model=ImpersonationGrantCreated,
    status_code=status.HTTP_201_CREATED,
    responses=_ERRORS,
)
def create_grant(
    payload: ImpersonationGrantCreate,
    request: Request,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _require_platform_admin(principal)
    grant, _session, token = impersonation.create_grant(
        db,
        tenant_id=payload.tenant_id,
        grantor=principal.key_id,
        target_user=payload.target_user,
        reason=payload.reason,
        mode=payload.mode,
        ttl_minutes=payload.ttl_minutes,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    db.commit()
    db.refresh(grant)
    return ImpersonationGrantCreated(**_read(grant).model_dump(), token=token)


@router.get(
    "/impersonation/grants",
    response_model=list[ImpersonationGrantRead],
    responses=_ERRORS,
)
def list_grants(
    tenant_id: str | None = Query(default=None),
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _require_platform_admin(principal)
    return [_read(row) for row in impersonation.list_grants(db, tenant_id=tenant_id)]


@router.post(
    "/impersonation/grants/{grant_id}/revoke",
    response_model=ImpersonationGrantRead,
    responses=_ERRORS,
)
def revoke_grant(
    grant_id: str,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    _require_platform_admin(principal)
    grant = impersonation.revoke_grant(db, grant_id, actor=principal.key_id)
    db.commit()
    db.refresh(grant)
    return _read(grant)


@router.get("/impersonation/current", response_model=ImpersonationCurrent)
def current(principal: Principal = Depends(get_principal)):
    if not principal.impersonator:
        return ImpersonationCurrent(active=False)
    return ImpersonationCurrent(
        active=True,
        tenant_id=principal.tenant_id,
        grantor=principal.impersonator,
        mode=principal.impersonation_mode,
    )


@router.post("/impersonation/end", response_model=ImpersonationEndResult, responses=_ERRORS)
def end(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
):
    raw, _from_cookie = _extract_key(authorization, x_api_key, request)
    if not raw:
        raise AppError(ErrorCode.UNAUTHORIZED, "缺少代操作令牌", status_code=401)
    impersonation.end_session(db, raw, actor=principal.key_id)
    db.commit()
    return ImpersonationEndResult(ended=True)
