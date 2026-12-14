"""连接器的 OAuth 授权码流程（P1）。

与登录 OAuth 的关系：**复用同一套思路，不复用同一份配置**——

- state 是**签名无状态令牌**（不落库），多副本也能校验；签名密钥来自
  ``SECRETS_KEY``（连接器凭证本来就依赖它），而不是登录 OAuth 的 client secret，
  这样「登录用 OAuth」与「连接器用 OAuth」互不牵连；
- 授权端点 / 令牌端点 / scope 写在**目录**里（内容随版本走），
  ``client_id`` / ``client_secret`` 由平台超管配在 ``CONNECTOR_OAUTH_CLIENTS``
  ——一个部署对应一个应用，用户在厂商页面上看到的是 Prism。

令牌只存密文（与连接器凭证同一套 AAD），落库字段见 ``instances.py``。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import ConnectorOAuthClient, settings
from app.core.errors import AppError, ErrorCode
from app.services.connectors.catalog import ConnectorEntry, require_entry
from app.services.governance import secrets as secrets_service

STATE_VERSION = 1

# 测试注入点：回调端点没法把 transport 一路传进来，所以留一个模块级覆盖。
# 生产恒为 None —— 与 core/oidc.py 的 `set_jwks_transport` 是同一套做法。
_transport_override: httpx.AsyncBaseTransport | None = None


def set_oauth_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _transport_override
    _transport_override = transport


def _transport(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncBaseTransport | None:
    return transport if transport is not None else _transport_override


def _signing_key() -> bytes:
    """用 SECRETS_KEY 当 HMAC 密钥（未配置时 503，与凭证加密同一句提示）。"""
    return secrets_service._key()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(body: bytes) -> str:
    return _b64(hmac.new(_signing_key(), body, hashlib.sha256).digest())


def make_state(
    *,
    kind: str,
    instance_id: str,
    tenant_id: str,
    redirect_uri: str,
    code_verifier: str,
    next_path: str = "/connectors",
) -> str:
    payload = {
        "v": STATE_VERSION,
        "kind": kind,
        "instance_id": instance_id,
        "tenant": tenant_id,
        "redirect_uri": redirect_uri[:1000],
        "verifier": code_verifier,
        "next": next_path[:500],
        "ts": int(time.time()),
        "nonce": secrets.token_urlsafe(12),
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{body}.{_sign(body.encode())}"


def read_state(state: str) -> dict[str, Any]:
    body, _, signature = (state or "").partition(".")
    if not body or not signature:
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 格式非法", status_code=422)
    if not hmac.compare_digest(signature, _sign(body.encode())):
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 签名不匹配", status_code=422)
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 无法解析", status_code=422) from exc
    if not isinstance(payload, dict) or payload.get("v") != STATE_VERSION:
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 版本不支持", status_code=422)
    ttl = max(60, int(settings.connector_oauth_state_ttl_seconds))
    if int(time.time()) - int(payload.get("ts") or 0) > ttl:
        raise AppError(ErrorCode.VALIDATION_ERROR, "OAuth state 已过期，请重新发起授权", status_code=422)
    return payload


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def redirect_uri_for(request_base: str) -> str:
    configured = (settings.connector_oauth_redirect_uri or "").strip()
    if configured:
        return configured
    return f"{request_base.rstrip('/')}/api/v1/connectors/oauth/callback"


@dataclass(frozen=True)
class OAuthClient:
    entry: ConnectorEntry
    client_id: str
    client_secret: str


def client_for(kind: str) -> OAuthClient:
    """目录 + 平台配置合起来才构成一个可用的 OAuth 客户端。"""
    entry = require_entry(kind)
    if not entry.authorize_url or not entry.token_url:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 的目录缺少 authorize_url / token_url",
            status_code=500,
        )
    configured: ConnectorOAuthClient | None = (settings.connector_oauth_clients or {}).get(kind)
    if configured is None or not configured.client_id.strip():
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"连接器 {kind} 未配置 OAuth 应用：平台超管需要在 "
            "CONNECTOR_OAUTH_CLIENTS 里填写 client_id / client_secret",
            status_code=503,
        )
    return OAuthClient(entry=entry, client_id=configured.client_id, client_secret=configured.client_secret)


def build_authorize_url(client: OAuthClient, *, redirect_uri: str, state: str, challenge: str) -> str:
    entry = client.entry
    query = {
        "response_type": "code",
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if entry.default_scopes:
        query["scope"] = entry.default_scopes
    for key, value in entry.extra_authorize_params:
        query[key] = value
    separator = "&" if "?" in entry.authorize_url else "?"
    return f"{entry.authorize_url}{separator}" + urlencode(query)


def _basic_auth(client: OAuthClient) -> httpx.BasicAuth | None:
    if client.entry.token_auth_style != "basic":
        return None
    return httpx.BasicAuth(client.client_id, client.client_secret)


def _token_payload(data: dict[str, Any], *, now: float | None = None) -> dict[str, str]:
    access = str(data.get("access_token") or "").strip()
    if not access:
        raise AppError(ErrorCode.UNAUTHORIZED, "OAuth 令牌响应里没有 access_token", status_code=502)
    tokens = {"token": access}
    refresh = str(data.get("refresh_token") or "").strip()
    if refresh:
        tokens["refresh_token"] = refresh
    expires_in = data.get("expires_in")
    if isinstance(expires_in, int | float) and expires_in > 0:
        tokens["expires_at"] = str(int((now or time.time()) + float(expires_in)))
    scope = str(data.get("scope") or "").strip()
    if scope:
        tokens["scope"] = scope
    return tokens


async def exchange_code(
    client: OAuthClient,
    *,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, str]:
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client.client_id,
        "code_verifier": code_verifier,
    }
    basic = _basic_auth(client)
    if basic is None:
        form["client_secret"] = client.client_secret
    async with httpx.AsyncClient(timeout=15, transport=_transport(transport)) as http:
        response = await http.post(
            client.entry.token_url,
            data=form,
            auth=basic if basic is not None else httpx.USE_CLIENT_DEFAULT,
            headers={"Accept": "application/json"},
        )
    if response.status_code >= 400:
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            f"授权码兑换失败（HTTP {response.status_code}），请重新授权",
            status_code=401,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise AppError(ErrorCode.UNAUTHORIZED, "授权码兑换返回了非 JSON 响应", status_code=502) from exc
    if not isinstance(payload, dict):
        raise AppError(ErrorCode.UNAUTHORIZED, "授权码兑换返回格式不正确", status_code=502)
    return _token_payload(payload)


async def refresh_access_token(
    client: OAuthClient,
    *,
    refresh_token: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, str]:
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client.client_id,
    }
    basic = _basic_auth(client)
    if basic is None:
        form["client_secret"] = client.client_secret
    async with httpx.AsyncClient(timeout=15, transport=_transport(transport)) as http:
        response = await http.post(
            client.entry.token_url,
            data=form,
            auth=basic if basic is not None else httpx.USE_CLIENT_DEFAULT,
            headers={"Accept": "application/json"},
        )
    if response.status_code >= 400:
        raise AppError(ErrorCode.UNAUTHORIZED, "刷新令牌失败，需要重新授权", status_code=401)
    payload = response.json()
    if not isinstance(payload, dict):
        raise AppError(ErrorCode.UNAUTHORIZED, "刷新令牌返回格式不正确", status_code=502)
    tokens = _token_payload(payload)
    # 有些厂商刷新时不回新的 refresh_token：沿用旧的，否则下一次刷新会失效。
    tokens.setdefault("refresh_token", refresh_token)
    return tokens
