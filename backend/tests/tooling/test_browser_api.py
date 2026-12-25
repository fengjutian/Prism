"""浏览器会话运维接口：列会话、断开、跨租户隔离。

会话租约在进程内存里，所以这里直接往 `_LEASES` 铺场景——不启动 Chrome，
也不需要真跑一次模型。真实会话的生命周期在 `test_browser_tools.py` 里测。
"""

from __future__ import annotations

import time
from collections import deque
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services.browser import sessions as browser_sessions
from app.services.browser import tools


def _seed(
    profile: str,
    *,
    tenant: str = "default",
    agent: str | None = "agent-1",
    idle_seconds: float = 0.0,
) -> SimpleNamespace:
    session = SimpleNamespace()
    browser_sessions._LEASES[profile] = browser_sessions.Lease(
        session=session,
        profile=profile,
        tenant_id=tenant,
        agent_id=agent,
        started_at=time.time() - 30,
        last_used=time.monotonic() - idle_seconds,
        last_action="browser.navigate",
        last_url="https://example.com/",
    )
    return session


@pytest.fixture(autouse=True)
def _clear_leases():
    browser_sessions._LEASES.clear()
    yield
    browser_sessions._LEASES.clear()


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------


def test_list_sessions_returns_empty_list_when_nothing_is_running(client):
    response = client.get("/api/v1/browser/sessions")

    assert response.status_code == 200
    assert response.json() == []


def test_list_sessions_returns_current_tenant_only(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    _seed("t-default-a-agent-1")
    _seed("t-other-a-agent-1", tenant="other")

    response = client.get("/api/v1/browser/sessions")

    assert response.status_code == 200
    rows = response.json()
    assert [row["profile"] for row in rows] == ["t-default-a-agent-1"]
    assert rows[0]["agent_id"] == "agent-1"
    assert rows[0]["last_url"] == "https://example.com/"
    assert rows[0]["last_action"] == "browser.navigate"
    assert rows[0]["uptime_seconds"] >= 30


def test_list_sessions_returns_empty_when_browser_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", False)
    _seed("t-default-a-agent-1")

    response = client.get("/api/v1/browser/sessions")

    assert response.status_code == 200
    assert response.json() == []


def test_list_sessions_includes_last_screenshot(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    _seed("t-default-a-agent-1")
    browser_sessions._LEASES["t-default-a-agent-1"].last_screenshot = {
        "artifact_id": "artifact-1",
        "path": "screenshots/page.png",
        "size": 1234,
    }

    row = client.get("/api/v1/browser/sessions").json()[0]

    assert row["last_screenshot"]["artifact_id"] == "artifact-1"
    assert row["last_screenshot"]["path"] == "screenshots/page.png"


# ---------------------------------------------------------------------------
# 断开
# ---------------------------------------------------------------------------


def test_live_frame_returns_jpeg_only_for_current_tenant(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)

    async def initialize_session_loop():
        browser_sessions._lock()

    client.portal.call(initialize_session_loop)
    session = _seed("t-default-preview")
    _seed("t-other-preview", tenant="other")
    clicks = []

    async def send(method, options):
        if method == "Page.getLayoutMetrics":
            return {"cssVisualViewport": {"clientWidth": 800, "clientHeight": 600}}
        assert method == "Page.captureScreenshot"
        assert options["format"] == "jpeg"
        return {"data": "/9j/2Q=="}

    async def click(*, x, y):
        clicks.append((x, y))
        return SimpleNamespace(success=True)

    session._internal = SimpleNamespace(client=SimpleNamespace(send=send))
    session.click = click
    response = client.get("/api/v1/browser/sessions/t-default-preview/frame")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == b"\xff\xd8\xff\xd9"
    assert client.get("/api/v1/browser/sessions/t-other-preview/frame").status_code == 404
    payload = {"revision": response.headers["X-Browser-Frame"], "x": 0.25, "y": 0.5}
    assert client.post("/api/v1/browser/sessions/t-other-preview/click", json=payload).status_code == 404
    assert (
        client.post(
            "/api/v1/browser/sessions/t-default-preview/click", json={**payload, "revision": "0" * 64}
        ).status_code
        == 409
    )
    assert clicks == []
    assert client.post("/api/v1/browser/sessions/t-default-preview/click", json=payload).status_code == 200
    assert clicks == [(200, 300)]


def test_close_unknown_session_returns_404(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)

    response = client.delete("/api/v1/browser/sessions/t-default-a-nobody")

    assert response.status_code == 404


def test_close_other_tenant_session_returns_404_and_keeps_it(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    _seed("t-other-a-agent-1", tenant="other")

    response = client.delete("/api/v1/browser/sessions/t-other-a-agent-1")

    assert response.status_code == 404
    # 404 之后租约必须还在：不能因为「探测失败」顺手把人家的会话关了
    assert "t-other-a-agent-1" in browser_sessions._LEASES


def test_close_own_session_closes_and_returns_payload(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    _seed("t-default-a-agent-1")
    closed: list[str] = []

    async def fake_close(profile: str) -> bool:
        closed.append(profile)
        return True

    monkeypatch.setattr(browser_sessions, "close_session", fake_close)

    response = client.delete("/api/v1/browser/sessions/t-default-a-agent-1")

    assert response.status_code == 200
    assert response.json() == {"closed": True, "profile": "t-default-a-agent-1"}
    assert closed == ["t-default-a-agent-1"]


def test_close_returns_404_when_close_reports_nothing_to_close(client, monkeypatch):
    """竞态：鉴权时还在，等锁的时候被回收了。不能报成功。"""
    monkeypatch.setattr(settings, "browser_enabled", True)
    _seed("t-default-a-agent-1")

    async def fake_close(profile: str) -> bool:
        return False

    monkeypatch.setattr(browser_sessions, "close_session", fake_close)

    response = client.delete("/api/v1/browser/sessions/t-default-a-agent-1")

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 快照本身
# ---------------------------------------------------------------------------


def test_snapshot_sorts_by_idle_and_hides_other_tenants(client):
    _seed("t-default-a-old", idle_seconds=120)
    _seed("t-default-a-new", idle_seconds=1)
    _seed("t-other-a-x", tenant="other")

    rows = browser_sessions.snapshot("default")

    assert [row["profile"] for row in rows] == ["t-default-a-new", "t-default-a-old"]


def test_owns_checks_tenant():
    _seed("t-default-a-agent-1")

    assert browser_sessions.owns("default", "t-default-a-agent-1") is True
    assert browser_sessions.owns("other", "t-default-a-agent-1") is False
    assert browser_sessions.owns("default", "t-default-a-missing") is False


def test_management_disabled_and_invalid_agent(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", False)
    assert not client.get("/api/v1/browser/management").json()["enabled"]
    assert client.post("/api/v1/browser/sessions", json={}).status_code == 403
    monkeypatch.setattr(settings, "browser_enabled", True)
    assert client.post("/api/v1/browser/sessions", json={"agent_id": "missing"}).status_code == 404


def test_manual_browser_lifecycle(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "example.com")
    monkeypatch.setattr(browser_sessions, "profile_directory", lambda: tmp_path)
    monkeypatch.setattr(browser_sessions, "_require_octop_browser", lambda: None)
    monkeypatch.setattr(tools, "_require_dependency", lambda: None)
    monkeypatch.setattr(browser_sessions, "_history", deque(maxlen=200))

    async def stop(*, kill):
        assert kill

    async def create(profile):
        assert browser_sessions.launch_headless.get() is False
        (tmp_path / profile).mkdir()
        return SimpleNamespace(close=stop)

    monkeypatch.setattr(browser_sessions, "_create", create)
    route = "/api/v1/browser/sessions"
    assert client.post(route, json={"url": "https://blocked.test"}).status_code == 403
    assert not browser_sessions.lease_profiles()
    response = client.post(route, json={"headless": False})
    assert response.json() == {"profile": "t-default-a-shared"}
    assert client.post(route, json={}).status_code == 409
    assert client.delete(route + "/t-default-a-shared").status_code == 200
    data = client.get("/api/v1/browser/management").json()
    assert data["environments"][0]["saved"]
    assert data["history"][0]["actions"][0]["action"] == "browser.session.start"
    assert not browser_sessions.recent_sessions("other")


def test_preview_controls_and_cors(client, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)

    async def init():
        browser_sessions._lock()

    client.portal.call(init)
    session = _seed("t-default-live")
    _seed("t-other-live", tenant="other")
    events = []

    async def send(method, params):
        if method == "Page.captureScreenshot":
            return {"data": "/9j/2Q=="}
        if method == "Page.getLayoutMetrics":
            return {"cssVisualViewport": {"clientWidth": 800, "clientHeight": 600}}
        events.append((method, params))
        return {"result": {"value": "selected"}}

    session._internal = SimpleNamespace(client=SimpleNamespace(send=send))
    url = "/api/v1/browser/sessions/t-default-live"
    frame = client.get(url + "/frame", headers={"Origin": "http://localhost:5173"})
    assert "X-Browser-Frame" in frame.headers["access-control-expose-headers"]
    assert "Content-Disposition" in frame.headers["access-control-expose-headers"]
    rev = frame.headers["X-Browser-Frame"]
    payload = {"revision": rev, "kind": "text", "text": "你好"}
    assert client.post(url.replace("default", "other") + "/input", json=payload).status_code == 404
    assert client.post(url + "/input", json={**payload, "revision": "0" * 64}).status_code == 409
    assert client.post(url + "/input", json={**payload, "kind": "key", "key": "F12"}).status_code == 422
    assert not events
    assert client.post(url + "/input", json=payload).status_code == 200
    assert events[-1] == ("Input.insertText", {"text": "你好"})
    assert client.post(url + "/input", json={"revision": rev, "kind": "key", "key": "Enter"}).status_code == 200
    assert [e[1]["type"] for e in events[-2:]] == ["keyDown", "keyUp"]
    wheel = {"revision": rev, "kind": "wheel", "x": 0.5, "y": 0.25, "dx": 0, "dy": 120}
    assert client.post(url + "/input", json=wheel).status_code == 200
    assert events[-1][1] == {"type": "mouseWheel", "x": 400, "y": 150, "deltaX": 0, "deltaY": 120}
    assert client.post(url + "/input", json={"revision": rev, "kind": "copy"}).json() == {"text": "selected"}

    async def navigate():
        await browser_sessions.record_action("t-default-live", action="browser.navigate")

    client.portal.call(navigate)
    assert client.post(url + "/input", json=payload).status_code == 409
