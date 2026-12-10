"""OAuth 授权码登录与 LDAP 登录：配置门、state 签名、身份落库与会话签发。

两条路径都不联网：
- OAuth 用 `httpx.MockTransport` 打桩；
- LDAP 用假的 ldap3 模块（`_import_ldap` 是注入点）。
"""

from __future__ import annotations

import types

import httpx
import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Membership, User
from app.services.identity import ldap_auth, oauth_login

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731


def _enable_oauth(monkeypatch) -> None:
    monkeypatch.setattr(settings, "oauth_login_enabled", True)
    monkeypatch.setattr(settings, "oauth_authorize_url", "https://idp.example.com/authorize")
    monkeypatch.setattr(settings, "oauth_token_url", "https://idp.example.com/token")
    monkeypatch.setattr(settings, "oauth_userinfo_url", "https://idp.example.com/userinfo")
    monkeypatch.setattr(settings, "oauth_client_id", "client-1")
    monkeypatch.setattr(settings, "oauth_client_secret", "secret-1")
    monkeypatch.setattr(settings, "oauth_redirect_uri", "https://app.example.com/auth/oauth/callback")


def _patch_oauth_transport(monkeypatch, *, token_status: int = 200) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            if token_status >= 400:
                return httpx.Response(token_status, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "at-1", "token_type": "bearer"})
        if request.url.path.endswith("/userinfo"):
            assert request.headers["authorization"] == "Bearer at-1"
            return httpx.Response(
                200,
                json={
                    "sub": "u-1",
                    "email": "user@example.com",
                    "name": "OAuth User",
                },
            )
        return httpx.Response(404)

    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(oauth_login.httpx, "AsyncClient", factory)


def _start(client) -> dict:
    response = client.get("/api/v1/auth/oauth/start", params={"next": "/runs"})
    assert response.status_code == 200, response.text
    return response.json()


def test_auth_methods_reports_enabled_providers(client, monkeypatch):
    monkeypatch.setattr(settings, "oauth_login_enabled", True)
    monkeypatch.setattr(settings, "ldap_enabled", True)
    body = client.get("/api/v1/auth/methods").json()
    assert body["password"] is True
    assert body["oauth"] is True
    assert body["ldap"] is True


def test_oauth_start_builds_a_signed_state(client, monkeypatch):
    _enable_oauth(monkeypatch)
    body = _start(client)
    assert body["authorize_url"].startswith("https://idp.example.com/authorize?")
    assert "code_challenge_method=S256" in body["authorize_url"]
    assert "client_id=client-1" in body["authorize_url"]
    state = httpx.URL(body["authorize_url"]).params["state"]
    payload = oauth_login.read_state(state)
    assert payload["next"] == "/runs"
    assert payload["redirect_uri"] == "https://app.example.com/auth/oauth/callback"
    assert payload["verifier"]


def test_oauth_callback_creates_user_membership_and_session(client, monkeypatch):
    _enable_oauth(monkeypatch)
    _patch_oauth_transport(monkeypatch)
    state = httpx.URL(_start(client)["authorize_url"]).params["state"]

    response = client.post("/api/v1/auth/oauth/callback", json={"code": "code-1", "state": state})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["access_token"].startswith("sess_")
    assert body["next"] == "/runs"

    with SessionLocal() as db:
        user = db.query(User).filter_by(subject="oauth:u-1").one()
        assert user.display_name == "OAuth User"
        membership = db.query(Membership).filter_by(subject="oauth:u-1").one()
        assert membership.role == "viewer"

    me = client.get("/api/v1/me", headers=H(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["key_id"] == "oauth:u-1"


def test_oauth_callback_rejects_a_tampered_state(client, monkeypatch):
    _enable_oauth(monkeypatch)
    _patch_oauth_transport(monkeypatch)
    state = httpx.URL(_start(client)["authorize_url"]).params["state"]
    tampered = state[:-1] + ("A" if state[-1] != "A" else "B")
    response = client.post(
        "/api/v1/auth/oauth/callback",
        json={"code": "code-1", "state": tampered},
    )
    assert response.status_code == 422


def test_oauth_callback_reports_a_failed_code_exchange(client, monkeypatch):
    _enable_oauth(monkeypatch)
    _patch_oauth_transport(monkeypatch, token_status=400)
    state = httpx.URL(_start(client)["authorize_url"]).params["state"]
    response = client.post("/api/v1/auth/oauth/callback", json={"code": "bad", "state": state})
    assert response.status_code == 401


def test_oauth_disabled_returns_404(client, monkeypatch):
    monkeypatch.setattr(settings, "oauth_login_enabled", False)
    assert client.get("/api/v1/auth/oauth/start").status_code == 404
    assert (
        client.post(
            "/api/v1/auth/oauth/callback",
            json={"code": "c", "state": "s"},
        ).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# LDAP
# ---------------------------------------------------------------------------


class _FakeConnection:
    def __init__(self, server, *, user, password, receive_timeout, auto_bind):
        if password != "ldap-secret":
            raise RuntimeError("invalid credentials")
        self.response = [
            {
                "attributes": {"mail": ["alice@example.com"], "cn": ["Alice"]},
            }
        ]

    def search(self, *args, **kwargs):
        return True

    def unbind(self):
        return True


class _FakeServer:
    def __init__(self, url, **kwargs):
        self.url = url


def _fake_ldap(monkeypatch) -> None:
    fake = types.SimpleNamespace(
        Server=_FakeServer,
        Connection=_FakeConnection,
        NONE="NONE",
        BASE="BASE",
        utils=types.SimpleNamespace(dn=types.SimpleNamespace(escape_rdn=lambda value: value)),
    )
    monkeypatch.setattr(ldap_auth, "_import_ldap", lambda: fake)
    monkeypatch.setattr(settings, "ldap_enabled", True)
    monkeypatch.setattr(settings, "ldap_url", "ldap://ldap.example.com:389")
    monkeypatch.setattr(
        settings,
        "ldap_user_dn_template",
        "uid={username},ou=people,dc=example,dc=com",
    )


def test_ldap_login_creates_user_and_session(client, monkeypatch):
    _fake_ldap(monkeypatch)
    response = client.post(
        "/api/v1/auth/ldap/login",
        json={"username": "alice", "password": "ldap-secret"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    assert token.startswith("sess_")

    with SessionLocal() as db:
        user = db.query(User).filter_by(subject="ldap:alice").one()
        assert user.display_name == "Alice"
        assert db.query(Membership).filter_by(subject="ldap:alice").one().role == "viewer"

    me = client.get("/api/v1/me", headers=H(token))
    assert me.status_code == 200
    assert me.json()["key_id"] == "ldap:alice"


def test_ldap_profile_lookup_failure_logs_fallback(monkeypatch, caplog):
    _fake_ldap(monkeypatch)

    def fail_search(*args, **kwargs):
        raise TimeoutError("directory response may contain sensitive data")

    monkeypatch.setattr(_FakeConnection, "search", fail_search)

    profile = ldap_auth.authenticate(username="alice", password="ldap-secret")

    assert profile == {"subject": "ldap:alice", "email": "", "display_name": "alice"}
    record = next(record for record in caplog.records if record.name == ldap_auth.__name__)
    assert record.fields == {"error_type": "TimeoutError"}
    assert record.exc_info is None


def test_ldap_rejects_wrong_password(client, monkeypatch):
    _fake_ldap(monkeypatch)
    response = client.post(
        "/api/v1/auth/ldap/login",
        json={"username": "alice", "password": "wrong"},
    )
    assert response.status_code == 401
    assert "不正确" in response.json()["error"]["message"]


def test_ldap_disabled_returns_404(client, monkeypatch):
    monkeypatch.setattr(settings, "ldap_enabled", False)
    response = client.post(
        "/api/v1/auth/ldap/login",
        json={"username": "a", "password": "b"},
    )
    assert response.status_code == 404


def test_ldap_missing_template_returns_503(client, monkeypatch):
    monkeypatch.setattr(settings, "ldap_enabled", True)
    monkeypatch.setattr(settings, "ldap_url", "ldap://ldap.example.com")
    monkeypatch.setattr(settings, "ldap_user_dn_template", "")
    response = client.post(
        "/api/v1/auth/ldap/login",
        json={"username": "a", "password": "b"},
    )
    assert response.status_code == 503


@pytest.mark.parametrize("next_path", ["//evil.example.com", "https://evil.example.com"])
def test_oauth_next_is_restricted_to_internal_paths(client, monkeypatch, next_path):
    _enable_oauth(monkeypatch)
    body = client.get("/api/v1/auth/oauth/start", params={"next": next_path}).json()
    state = httpx.URL(body["authorize_url"]).params["state"]
    assert oauth_login.read_state(state)["next"] == "/chat"
