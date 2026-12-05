"""连接器的 OAuth 端点：发起授权、回跳换令牌、手动刷新。

单独一个模块的理由：端点模块有 400 行的硬上限（见 tests/platform/test_api_layout.py），
把授权流程和实例管理塞在一个文件里会顶破它——两者本来就是两件事。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_principal, principal_actor, require_permission
from app.api.v1.tools.connectors import _read, require_connectors_enabled
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import WRITE_TOOLS, Principal
from app.core.tenancy import reset_tenant, set_tenant
from app.models.entities import ConnectorInstance
from app.schemas.dto import ConnectorInstanceRead
from app.services.audit.service import AuditService
from app.services.connectors import oauth
from app.services.connectors.instances import (
    ConnectorService,
    decrypt_credentials,
    require_writable,
    save_tokens,
)

router = APIRouter(tags=["connectors"])

# ---------------------------------------------------------------------------
# OAuth 授权（P1）
# ---------------------------------------------------------------------------


def _success_url(*, ok: bool, kind: str) -> str:
    """回到前端。默认 ``/settings``；反代部署可用 CONNECTOR_OAUTH_SUCCESS_URL 覆盖。"""
    base = (settings.connector_oauth_success_url or "").strip()
    if not base:
        origins = settings.cors_origin_list
        base = origins[0] if origins else ""
    base = base.rstrip("/")
    status = "connected" if ok else "error"
    return f"{base}/settings?connector={kind}&status={status}"


@router.get(
    "/connectors/{kind}/oauth/start",
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
def oauth_start(
    kind: str,
    request: Request,
    instance_id: str,
    as_json: bool = False,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """跳转到厂商授权页。

    ``client_id`` / ``client_secret`` 来自平台配置；目录只提供端点与 scope。
    """
    service = ConnectorService(db)
    instance = service.get_visible(instance_id, principal)
    if instance.kind != kind:
        raise AppError(ErrorCode.NOT_FOUND, "连接器类型与实例不匹配", status_code=404)
    require_writable(instance, principal)

    client = oauth.client_for(kind)
    verifier, challenge = oauth.pkce_pair()
    redirect_uri = oauth.redirect_uri_for(str(request.base_url).rstrip("/"))
    state = oauth.make_state(
        kind=kind,
        instance_id=instance.id,
        tenant_id=principal.tenant_id,
        redirect_uri=redirect_uri,
        code_verifier=verifier,
    )
    AuditService(db).record(
        action="connector.oauth.started",
        actor=principal_actor(principal),
        resource=f"connector:{instance.id}",
        decision="allow",
        reason=f"发起 {kind} 授权",
        detail={"kind": kind},
    )
    db.commit()
    authorize_url = oauth.build_authorize_url(
        client, redirect_uri=redirect_uri, state=state, challenge=challenge
    )
    if as_json:
        # 浏览器导航带不了 Authorization 头，所以前端先用带凭据的 fetch 拿 URL，
        # 再 window.location.assign —— 直接用 302 会让 start 端点无法鉴权。
        return {"url": authorize_url, "state": state}
    return RedirectResponse(authorize_url, status_code=302)


@router.get("/connectors/oauth/callback", include_in_schema=False)
async def oauth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    """厂商回跳。**免认证**：身份来自签名 state，而不是请求头。"""
    require_connectors_enabled()
    if error:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, f"厂商返回授权错误：{error}", status_code=400
        )
    if not code:
        raise AppError(ErrorCode.VALIDATION_ERROR, "缺少授权码", status_code=422)

    payload = oauth.read_state(state or "")
    reset = set_tenant(str(payload.get("tenant") or "default"))
    try:
        instance = db.get(ConnectorInstance, str(payload.get("instance_id") or ""))
        if instance is None or instance.kind != payload.get("kind"):
            raise AppError(ErrorCode.NOT_FOUND, "连接器实例不存在", status_code=404)
        client = oauth.client_for(instance.kind)
        tokens = await oauth.exchange_code(
            client,
            code=code,
            redirect_uri=str(payload.get("redirect_uri") or ""),
            code_verifier=str(payload.get("verifier") or ""),
        )
        save_tokens(db, instance, tokens)
        AuditService(db).record(
            action="connector.oauth.completed",
            actor=instance.created_by or "system",
            resource=f"connector:{instance.id}",
            decision="allow",
            reason=f"完成 {instance.kind} 授权",
            detail={"kind": instance.kind},
        )
        db.commit()
    finally:
        reset_tenant(reset)
    return RedirectResponse(_success_url(ok=True, kind=instance.kind), status_code=303)


@router.post(
    "/connector-instances/{instance_id}/refresh",
    response_model=ConnectorInstanceRead,
    dependencies=[Depends(require_connectors_enabled), Depends(get_principal)],
)
async def refresh_instance(
    instance_id: str,
    principal: Principal = Depends(require_permission(WRITE_TOOLS)),
    db: Session = Depends(get_db),
):
    """手动刷新 OAuth 令牌（企业网络里常需要「点一下重连」）。"""
    service = ConnectorService(db)
    instance = service.get_visible(instance_id, principal)
    require_writable(instance, principal)
    if instance.auth_kind != "oauth2":
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "只有 OAuth 连接器需要刷新令牌", status_code=422
        )
    credentials = decrypt_credentials(instance)
    refresh_token = str(credentials.get("refresh_token") or "")
    if not refresh_token:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "没有 refresh_token，需要重新授权", status_code=422
        )
    client = oauth.client_for(instance.kind)
    tokens = await oauth.refresh_access_token(client, refresh_token=refresh_token)
    save_tokens(db, instance, tokens)
    AuditService(db).record(
        action="connector.oauth.refreshed",
        actor=principal_actor(principal),
        resource=f"connector:{instance.id}",
        decision="allow",
        reason="刷新连接器令牌",
        detail={"kind": instance.kind},
    )
    db.commit()
    return _read(instance)
