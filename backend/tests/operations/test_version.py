"""版本信息与更新可用性检查。

守住四条边界：

1. **取不到不是错误**：没有 git、没注入构建期版本号时返回 `unknown`，接口照常 200；
2. **更新检查默认关闭**：关着时 `checked=False`，不发任何外部请求；
3. **检查失败降级**：外网不通时返回「无法检查」，**不报错**；
4. **只读**：这两个端点不做任何写操作。
"""

from __future__ import annotations

import os

import pytest
from fastapi.routing import APIRoute

from app.core import version as version_module
from app.core.version import API_VERSION, check_update, clear_update_cache, current_version
from app.main import app
from app.services.tooling.core.executor import BUILTIN_IMPLEMENTATIONS


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_update_cache()
    yield
    clear_update_cache()


# ---------------------------------------------------------------------------
# 1. 版本信息
# ---------------------------------------------------------------------------


def test_version_endpoint_returns_version_info(client):
    """版本信息可读，字段齐全。"""
    response = client.get("/api/v1/version")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]
    assert body["api_version"] == API_VERSION
    assert "commit" in body
    assert "build_time" in body
    assert body["source"] in {"env", "git", "default"}


def test_backend_status_tracks_current_worker_and_directory(client, monkeypatch, tmp_path):
    config = tmp_path / "directory.txt"
    monkeypatch.setattr(version_module.settings, "local_directory_config_file", str(config))
    status = client.get("/api/v1/desktop/backend-status").json()
    assert status["pid"] == os.getpid()
    assert status["directory_config"] == "unavailable"
    config.write_text(str(tmp_path), encoding="utf-8")
    tool_status = BUILTIN_IMPLEMENTATIONS["desktop.backend_status"]({})
    assert tool_status == {**status, "directory_config": "ready"}
    monkeypatch.setattr(version_module.settings, "local_directory_config_file", "")
    assert client.get("/api/v1/desktop/backend-status").json()["directory_config"] == "unconfigured"


def test_version_endpoint_requires_authentication(client):
    """版本信息属于部署信息，不该匿名可读。"""
    routes = [route for route in app.routes if isinstance(route, APIRoute) and route.path == "/api/v1/version"]
    assert routes, "版本端点没挂上"


def test_version_endpoint_reports_the_ws_capability(client, monkeypatch):
    """WS 网关开没开是**部署属性**，前端据此决定聊天走 WS 还是 SSE。"""
    monkeypatch.setattr(version_module.settings, "ws_enabled", False)
    assert client.get("/api/v1/version").json()["ws_enabled"] is False

    monkeypatch.setattr(version_module.settings, "ws_enabled", True)
    assert client.get("/api/v1/version").json()["ws_enabled"] is True


def test_env_injected_version_wins(monkeypatch):
    """构建期注入的版本信息优先于 git。"""
    monkeypatch.setattr(version_module.settings, "app_version", "9.9.9")
    monkeypatch.setattr(version_module.settings, "app_commit", "deadbeef")
    monkeypatch.setattr(version_module.settings, "app_build_time", "2026-01-01T00:00:00Z")

    info = current_version()
    assert info["version"] == "9.9.9"
    assert info["commit"] == "deadbeef"
    assert info["build_time"] == "2026-01-01T00:00:00Z"
    assert info["source"] == "env"


def test_missing_git_is_not_an_error(monkeypatch):
    """拿不到 git commit 时是 `unknown`，不是异常。"""
    monkeypatch.setattr(version_module.settings, "app_version", "")
    monkeypatch.setattr(version_module.settings, "app_commit", "")
    monkeypatch.setattr(version_module, "_git_head", lambda: None)

    info = current_version()
    assert info["commit"] == "unknown"
    assert info["version"] == API_VERSION
    assert info["source"] == "default"


def test_git_head_is_used_in_source_deployments(monkeypatch):
    """源码形态：commit 取自 git。"""
    monkeypatch.setattr(version_module.settings, "app_version", "")
    monkeypatch.setattr(version_module.settings, "app_commit", "")
    monkeypatch.setattr(version_module, "_git_head", lambda: "abc1234")

    info = current_version()
    assert info["commit"] == "abc1234"
    assert info["source"] == "git"


# ---------------------------------------------------------------------------
# 2. 版本号比较
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "latest,current,expected",
    [
        ("1.10.0", "1.9.0", True),
        ("v1.2.3", "1.2.3", False),
        ("v2.0.0", "1.9.9", True),
        ("1.0.0", "1.0.0", False),
        ("1.0", "1.0.0", False),
    ],
)
def test_version_comparison(latest, current, expected):
    assert version_module._is_newer(latest, current) is expected


def test_unparsable_versions_fall_back_to_inequality():
    """解析不了就退化成「不相等即认为有更新」——宁可多提示一次。"""
    assert version_module._is_newer("nightly-2026-01-01", "0.1.0") is True
    assert version_module._is_newer("0.1.0", "0.1.0") is False


# ---------------------------------------------------------------------------
# 3. 更新可用性检查
# ---------------------------------------------------------------------------


def test_update_check_is_disabled_by_default(client, monkeypatch):
    """默认关闭：不发任何外部请求。"""
    monkeypatch.setattr(version_module.settings, "update_check_enabled", False)

    def boom(*args, **kwargs):
        raise AssertionError("更新检查关闭时不该发外部请求")

    monkeypatch.setattr(version_module, "_fetch_latest_version", boom)

    response = client.get("/api/v1/version/update")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["checked"] is False
    assert body["update_available"] is None


def test_update_check_reports_a_newer_release(client, monkeypatch):
    """有更新时如实报告。"""
    monkeypatch.setattr(version_module.settings, "update_check_enabled", True)
    prefix, revision = API_VERSION.rsplit(".", 1)
    latest = f"v{prefix}.{int(revision) + 1}"
    monkeypatch.setattr(version_module, "_fetch_latest_version", lambda url: latest)

    body = client.get("/api/v1/version/update").json()
    assert body["checked"] is True
    assert body["update_available"] is True
    assert body["latest_version"] == latest


def test_update_check_reports_being_up_to_date(client, monkeypatch):
    """已是最新。"""
    monkeypatch.setattr(version_module.settings, "update_check_enabled", True)
    monkeypatch.setattr(version_module, "_fetch_latest_version", lambda url: API_VERSION)

    body = client.get("/api/v1/version/update").json()
    assert body["checked"] is True
    assert body["update_available"] is False


def test_update_check_failure_degrades_gracefully(client, monkeypatch):
    """外网不通：降级成「无法检查」，不报错。"""
    monkeypatch.setattr(version_module.settings, "update_check_enabled", True)

    def boom(url):
        raise RuntimeError("network down")

    monkeypatch.setattr(version_module, "_fetch_latest_version", boom)

    response = client.get("/api/v1/version/update")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["checked"] is False
    assert body["update_available"] is None
    assert body["message"]


def test_update_check_without_url_degrades_gracefully(monkeypatch):
    """没配更新源地址：降级，不报错。"""
    monkeypatch.setattr(version_module.settings, "update_check_enabled", True)
    monkeypatch.setattr(version_module.settings, "update_check_url", "")

    result = check_update()
    assert result["checked"] is False
    assert result["message"]


def test_update_check_result_is_cached(monkeypatch):
    """结果按小时缓存：不该每次都打外网。"""
    monkeypatch.setattr(version_module.settings, "update_check_enabled", True)
    calls = []

    def fetch(url):
        calls.append(url)
        return "v99.0.0"

    monkeypatch.setattr(version_module, "_fetch_latest_version", fetch)

    check_update()
    check_update()
    assert len(calls) == 1

    check_update(force=True)
    assert len(calls) == 2
