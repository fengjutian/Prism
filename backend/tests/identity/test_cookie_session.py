"""SSO Cookie 会话 + CSRF 防护。

守住五条边界：

1. **默认关闭**：没开时 cookie 完全不起作用，现有行为逐字节不变；
2. **优先级**：Authorization 头 > X-API-Key 头 > Cookie；
3. **只带 cookie 也能访问**（免 token 通道）；
4. **cookie 认证的写请求缺 CSRF 头 → 403**；
5. **头认证的写请求不受 CSRF 影响**（SDK / CLI 不被挡住）。

## 为什么必须有 `browser` 夹具

`conftest.py` 的 `admin_auth` 是 **autouse** 的，会给共用 client 挂上
`Authorization: Bearer <admin key>`。浏览器**不会**自动加这个头——
它是 JS 手动加的。所以要测 cookie 通道，就必须先把那个头摘掉，
否则测的其实是「头认证」路径，CSRF 分支根本进不去。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.cookie_session import CSRF_COOKIE_NAME, SESSION_COOKIE_NAME


@pytest.fixture
def cookie_session_enabled(monkeypatch):
    monkeypatch.setattr(settings, "cookie_session_enabled", True)
    monkeypatch.setattr(settings, "cookie_secure", False)


@pytest.fixture
def browser(client):
    """浏览器模式：请求不带 Authorization 头，只带 cookie。

    `conftest.admin_auth`（autouse）给 client 挂了 Authorization 头，
    这里摘掉——它模拟的是「用户浏览器里没有存 token，只有 HttpOnly cookie」。
    """
    original = client.headers.pop("authorization", None)
    client.cookies.clear()
    yield client
    client.cookies.clear()
    if original is not None:
        client.headers["Authorization"] = original


def _login(client, admin_key: str, username: str = "cookieuser", password: str = "sup3rsecret"):
    """建一个能登录的本地账号并登录，返回 (响应, csrf_token)。

    建号与加成员关系需要 admin 凭据（显式传 `Authorization` 头）；
    **登录本身不带头**——那才是浏览器会做的事。

    `POST /users` 的字段是 `display_name`（用户名由它派生）。
    """
    admin_headers = {"Authorization": f"Bearer {admin_key}"}
    created = client.post(
        "/api/v1/users",
        json={
            "display_name": username,
            # subject 归一化成 `local:<name>`，与密码登录的用户名对得上
            "subject": username,
            "password": password,
        },
        headers=admin_headers,
    )
    # 409 = 这个用例已经建过（同一个库跨用例复用）
    assert created.status_code in (200, 201, 409), created.text
    # 给这个用户一个 admin 成员关系：默认是 viewer，写不了 Agent。
    client.post(
        "/api/v1/memberships",
        json={"subject": f"local:{username}", "role": "admin"},
        headers=admin_headers,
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
    client.cookies.clear()
    response = client.post(
        "/api/v1/auth/password/login",
        json={"username": "nobody", "password": "nope"},
    )
    # 登录失败也照样不种 cookie
    assert response.status_code != 200 or SESSION_COOKIE_NAME not in client.cookies
    assert SESSION_COOKIE_NAME not in client.cookies


def test_cookie_session_is_off_by_default():
    assert settings.cookie_session_enabled is False


# ---------------------------------------------------------------------------
# 2. 登录种 cookie
# ---------------------------------------------------------------------------


def test_login_sets_session_and_csrf_cookies(browser, cookie_session_enabled, make_key):
    response, csrf = _login(browser, make_key("admin"))
    assert csrf, "登录应当种下 csrf_token cookie"
    set_cookies = response.headers.get_list("set-cookie")
    joined = " ".join(set_cookies)
    assert SESSION_COOKIE_NAME in joined
    assert "HttpOnly" in joined  # 会话 cookie 必须 HttpOnly
    assert "SameSite=lax" in joined.replace("SameSite=Lax", "SameSite=lax")
    # csrf cookie 故意**不是** HttpOnly
    csrf_lines = [line for line in set_cookies if CSRF_COOKIE_NAME in line]
    assert csrf_lines and "HttpOnly" not in csrf_lines[0]


def test_access_token_is_still_returned(browser, cookie_session_enabled, make_key):
    """响应体里的 access_token 照旧保留——现有前端测试与外部脚本不破。"""
    response, _ = _login(browser, make_key("admin"))
    body = response.json()
    assert body["access_token"].startswith("sess_")


# ---------------------------------------------------------------------------
# 3. 只带 cookie 也能访问
# ---------------------------------------------------------------------------


def test_cookie_only_request_is_authenticated(browser, cookie_session_enabled, make_key):
    """免 token 通道：只带 cookie（无 Authorization）也能访问。"""
    _login(browser, make_key("admin"))
    # cookie 已经在 client 的罐子里，后续请求自动带上
    me = browser.get("/api/v1/me")
    assert me.status_code == 200, me.text


# ---------------------------------------------------------------------------
# 4. CSRF
# ---------------------------------------------------------------------------


def test_write_without_csrf_header_is_refused(browser, cookie_session_enabled, make_key):
    """cookie 认证的写请求缺 CSRF 头 → 403。"""
    _login(browser, make_key("admin"))
    # 不带 X-CSRF-Token
    response = browser.post("/api/v1/agents", json={"name": "CSRF 代理创建"})
    assert response.status_code == 403, response.text


def test_write_with_wrong_csrf_token_is_refused(browser, cookie_session_enabled, make_key):
    _login(browser, make_key("admin"))
    response = browser.post(
        "/api/v1/agents",
        json={"name": "CSRF 代理创建"},
        headers={"X-CSRF-Token": "wrong-token"},
    )
    assert response.status_code == 403, response.text


def test_write_with_correct_csrf_token_passes(browser, cookie_session_enabled, make_key):
    _login(browser, make_key("admin"))
    _, csrf = _login(browser, make_key("admin"))
    response = browser.post(
        "/api/v1/agents",
        json={"name": "CSRF 代理创建"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text


def test_read_with_cookie_needs_no_csrf_header(browser, cookie_session_enabled, make_key):
    """安全方法不需要 CSRF token。"""
    _login(browser, make_key("admin"))
    response = browser.get("/api/v1/me")
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------------------
# 5. 头认证不受影响
# ---------------------------------------------------------------------------


def test_authorization_header_writes_are_not_blocked(browser, cookie_session_enabled, make_key):
    """SDK / CLI 走 Authorization 头 → 不受 CSRF 校验影响。"""
    response, _ = _login(browser, make_key("admin"))
    token = response.json()["access_token"]
    created = browser.post(
        "/api/v1/agents",
        json={"name": "SDK 建的 Agent"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert created.status_code == 201, created.text


def test_api_key_header_writes_are_not_blocked(browser, cookie_session_enabled, tenant_key):
    """X-API-Key 头同样不受影响。"""
    key = tenant_key("tenant-cookie", role="admin")
    created = browser.post(
        "/api/v1/agents",
        json={"name": "API Key 建的 Agent"},
        headers={"X-API-Key": key},
    )
    assert created.status_code == 201, created.text


def test_authorization_header_wins_over_cookie(browser, cookie_session_enabled, make_key):
    """两个都在时，Authorization 头优先——且因为走头，CSRF 不再校验。"""
    response, _ = _login(browser, make_key("admin"))
    token = response.json()["access_token"]
    created = browser.post(
        "/api/v1/agents",
        json={"name": "双凭据 Agent"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert created.status_code == 201, created.text


# ---------------------------------------------------------------------------
# 6. 登出
# ---------------------------------------------------------------------------


def test_logout_clears_the_cookies(browser, cookie_session_enabled, make_key):
    _login(browser, make_key("admin"))
    response = browser.post("/api/v1/auth/password/logout")
    assert response.status_code == 204, response.text
    # cookie 被删了
    assert browser.cookies.get(SESSION_COOKIE_NAME) is None
