"""SSO Cookie 会话 + CSRF 防护。

守住五条边界：

1. **默认关闭**：没开时 cookie 完全不起作用，现有行为逐字节不变；
2. **优先级**：Authorization 头 > X-API-Key 头 > Cookie；
3. **只带 cookie 也能访问**（免 token 通道）；
4. **cookie 认证的写请求缺 CSRF 头 → 403**；
5. **头认证的写请求不受 CSRF 影响**（SDK / CLI 不被挡住）。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.cookie_session import CSRF_COOKIE_NAME, SESSION_COOKIE_NAME


@pytest.fixture
def cookie_session_enabled(monkeypatch):
    monkeypatch.setattr(settings, "cookie_session_enabled", True)
    monkeypatch.setattr(settings, "cookie_secure", False)


def _login(client, username: str = "cookieuser", password: str = "sup3rsecret"):
    """建一个能登录的本地账号并登录，返回 (响应, csrf_token)。

    `POST /users` 的字段是 `display_name`（用户名由它派生）。
    """
    created = client.post(
        "/api/v1/users",
        json={
            "display_name": username,
            # subject 归一化成 `local:<name>`，与密码登录的用户名对得上
            "subject": username,
            "password": password,
        },
    )
    # 409 = 这个用例已经建过（同一个库跨用例复用）
    assert created.status_code in (200, 201, 409), created.text
    # 给这个用户一个 admin 成员关系：默认是 viewer，写不了 Agent。
    client.post(
        "/api/v1/memberships",
        json={"subject": f"local:{username}", "role": "admin"},
    )
    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    csrf = response.cookies.get(CSRF_COOKIE_NAME) or ""
    return response, csrf


# ---------------------------------------------------------------------------
# 1. 默认关闭
# ---------------------------------------------------------------------------


def test_cookie_is_not_set_when_disabled(client):
    """开关默认关：登录不种 cookie，现有行为不变。"""
    _login(client)
    # 登录响应里没有 cookie（TestClient 的 cookies 罐子里没有 session）
    assert SESSION_COOKIE_NAME not in client.cookies


def test_cookie_session_is_off_by_default():
    assert settings.cookie_session_enabled is False


# ---------------------------------------------------------------------------
# 2. 登录种 cookie
# ---------------------------------------------------------------------------


def test_login_sets_session_and_csrf_cookies(client, cookie_session_enabled):
    response, csrf = _login(client)
    assert csrf, "登录应当种下 csrf_token cookie"
    set_cookies = response.headers.get_list("set-cookie")
    joined = " ".join(set_cookies)
    assert SESSION_COOKIE_NAME in joined
    assert "HttpOnly" in joined  # 会话 cookie 必须 HttpOnly
    assert "SameSite=lax" in joined.replace("SameSite=Lax", "SameSite=lax")
    # csrf cookie 故意**不是** HttpOnly
    csrf_lines = [line for line in set_cookies if CSRF_COOKIE_NAME in line]
    assert csrf_lines and "HttpOnly" not in csrf_lines[0]


def test_access_token_is_still_returned(client, cookie_session_enabled):
    """响应体里的 access_token 照旧保留——现有前端测试与外部脚本不破。"""
    response, _ = _login(client)
    body = response.json()
    assert body["access_token"].startswith("sess_")


# ---------------------------------------------------------------------------
# 3. 只带 cookie 也能访问
# ---------------------------------------------------------------------------


def test_cookie_only_request_is_authenticated(client, cookie_session_enabled):
    """免 token 通道：只带 cookie（无 Authorization）也能访问。"""
    _login(client)
    # 把 sessionStorage 里的 token 忘掉，只留 cookie
    client.cookies.clear()
    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": "cookieuser", "password": "sup3rsecret"},
    )
    assert response.status_code == 200
    # TestClient 会自动带上 cookie
    me = client.get("/api/v1/me")
    assert me.status_code == 200, me.text


# ---------------------------------------------------------------------------
# 4. CSRF
# ---------------------------------------------------------------------------


def test_write_without_csrf_header_is_refused(client, cookie_session_enabled):
    """cookie 认证的写请求缺 CSRF 头 → 403。"""
    _login(client)
    client.cookies.clear()
    client.post(
        "/api/v1/auth/password/login",
        json={"username": "cookieuser", "password": "sup3rsecret"},
    )
    # 不带 X-CSRF-Token
    response = client.post("/api/v1/agents", json={"name": "CSRF 代理创建"})
    assert response.status_code == 403, response.text


def test_write_with_wrong_csrf_token_is_refused(client, cookie_session_enabled):
    _login(client)
    client.cookies.clear()
    _, csrf = _login(client)
    response = client.post(
        "/api/v1/agents",
        json={"name": "CSRF 代理创建"},
        headers={"X-CSRF-Token": "wrong-token"},
    )
    assert response.status_code == 403, response.text


def test_write_with_correct_csrf_token_passes(client, cookie_session_enabled):
    _login(client)
    client.cookies.clear()
    _, csrf = _login(client)
    response = client.post(
        "/api/v1/agents",
        json={"name": "CSRF 代理创建"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text


def test_read_with_cookie_needs_no_csrf_header(client, cookie_session_enabled):
    """安全方法不需要 CSRF token。"""
    _login(client)
    client.cookies.clear()
    _login(client)
    response = client.get("/api/v1/me")
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------------------
# 5. 头认证不受影响
# ---------------------------------------------------------------------------


def test_authorization_header_writes_are_not_blocked(client, cookie_session_enabled):
    """SDK / CLI 走 Authorization 头 → 不受 CSRF 校验影响。"""
    response, _ = _login(client)
    token = response.json()["access_token"]
    client.cookies.clear()
    created = client.post(
        "/api/v1/agents",
        json={"name": "SDK 建的 Agent"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert created.status_code == 201, created.text


def test_api_key_header_writes_are_not_blocked(client, cookie_session_enabled, tenant_key):
    """X-API-Key 头同样不受影响。"""
    key = tenant_key("tenant-cookie", role="admin")
    created = client.post(
        "/api/v1/agents",
        json={"name": "API Key 建的 Agent"},
        headers={"X-API-Key": key},
    )
    assert created.status_code == 201, created.text


# ---------------------------------------------------------------------------
# 6. 登出
# ---------------------------------------------------------------------------


def test_logout_clears_the_cookies(client, cookie_session_enabled):
    _login(client)
    client.cookies.clear()
    _login(client)
    response = client.post("/api/v1/auth/password/logout")
    assert response.status_code == 204, response.text
    # cookie 被删了
    assert client.cookies.get(SESSION_COOKIE_NAME) is None
