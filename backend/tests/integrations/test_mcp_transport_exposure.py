"""MCP 的传输信息（stdio / streamable-http）在接口上的可见性。

这里守的是一条**信息边界**，和「命令行只给平台超管看」是同一条论证：

- `command` / `args` 是宿主机的可执行文件与路径；
- `url` 里可能带着 token（query 参数）；
- `env` / `headers` 的**值**是凭据。

所以：非平台超管拿到的是**空命令行、空地址、只有名没有值的凭据列表**；
平台超管才看得到地址与命令行。但 `transport`（stdio / http）是**结构性信息**，
不泄露任何机密——两种角色都该知道「这台服务器走的是哪种传输」，否则界面上
只能显示一片空白。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ApiKey
from app.services.identity.api_keys import ApiKeyService

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mcp_echo_server.py"


@pytest.fixture
def mcp_dirs(tmp_path, monkeypatch):
    """受管目录与市场目录，各用一个独立子目录。"""
    managed = tmp_path / "managed"
    market = tmp_path / "market"
    managed.mkdir()
    market.mkdir()
    monkeypatch.setattr(settings, "mcp_server_dir", str(managed))
    monkeypatch.setattr(settings, "mcp_market_dir", str(market))
    monkeypatch.setattr(settings, "mcp_servers", {})
    return managed, market


@pytest.fixture
def platform_admin_key(admin_auth):
    """一把**平台超管**密钥（只能直接改库授予）。"""

    def _factory() -> str:
        name = f"platform-admin-transport-{uuid4().hex[:8]}"
        with SessionLocal() as db:
            _, raw = ApiKeyService(db).create(name=name, role="admin")
            record = db.scalar(select(ApiKey).where(ApiKey.name == name))
            assert record is not None
            record.is_platform_admin = True
            db.commit()
        return raw

    return _factory


def _write_entry(directory: Path, name: str, **overrides) -> Path:
    """在市场目录里放一个 MCP 服务器条目。"""
    entry = directory / name
    entry.mkdir(parents=True, exist_ok=True)
    manifest = {
        "name": name,
        "description": f"{name} 服务器",
        "command": sys.executable,
        "args": [str(FIXTURE)],
        "env": {"MCP_DEMO_TOKEN": "demo-token"},
        "timeout_seconds": 20.0,
    }
    manifest.update(overrides)
    (entry / "mcp.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return entry


def _http_entry(directory: Path, name: str = "remote_echo") -> Path:
    """一个 streamable-http 的条目：有 url 与 headers，没有 command。"""
    return _write_entry(
        directory,
        name,
        command="",
        args=[],
        env={},
        url="https://mcp.example.com/mcp?token=secret-token",
        headers={"Authorization": "Bearer secret-header"},
    )


def _installed(managed: Path, name: str, **overrides) -> Path:
    """在**受管目录**里放一个已安装的服务器。

    清单接口看的是「环境变量声明 + 受管目录里已安装的」两个来源的并集，
    不是市场目录——市场里的条目要先 ``install`` 才会进清单。
    """
    return _write_entry(managed, name, **overrides)


# ---------------------------------------------------------------------------
# 清单接口
# ---------------------------------------------------------------------------


def test_server_list_exposes_transport_to_everyone(client, mcp_dirs):
    """传输类型是结构性信息：两种角色都该知道。"""
    managed, _market = mcp_dirs
    _installed(managed, "stdio_demo")
    _http_entry(managed)

    body = client.get("/api/v1/mcp/servers").json()
    transports = {item["name"]: item["transport"] for item in body["servers"]}
    assert transports == {"stdio_demo": "stdio", "remote_echo": "http"}


def test_server_list_hides_command_and_url_from_non_admins(client, mcp_dirs, make_key):
    """租户管理员也看不到命令行与地址——地址里可能带 token。"""
    managed, _market = mcp_dirs
    _installed(managed, "stdio_demo")
    _http_entry(managed)
    client.headers["Authorization"] = f"Bearer {make_key('admin')}"

    body = client.get("/api/v1/mcp/servers").json()
    items = {item["name"]: item for item in body["servers"]}
    assert items["stdio_demo"]["command"] == ""
    assert items["stdio_demo"]["args"] == []
    assert items["remote_echo"]["command"] == ""
    assert items["remote_echo"]["url"] == ""


def test_server_list_shows_command_and_url_to_platform_admins(
    client, mcp_dirs, platform_admin_key
):
    managed, _market = mcp_dirs
    _installed(managed, "stdio_demo")
    _http_entry(managed)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    body = client.get("/api/v1/mcp/servers").json()
    items = {item["name"]: item for item in body["servers"]}
    assert items["stdio_demo"]["command"] == sys.executable
    assert items["remote_echo"]["url"].startswith("https://mcp.example.com/mcp")


def test_server_list_only_exposes_credential_names(client, mcp_dirs, platform_admin_key):
    """env / headers 的**值**任何角色都拿不到，只给名。

    地址本身是另一回事：平台超管看得到完整 url（连同 query 里的 token）——
    他们本来就能看到命令行、能装任意代码，这条边界不再单独拦。
    """
    managed, _market = mcp_dirs
    _http_entry(managed)
    _installed(managed, "stdio_demo")
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    body = client.get("/api/v1/mcp/servers").json()
    item = {entry["name"]: entry for entry in body["servers"]}["remote_echo"]
    assert item["header_keys"] == ["Authorization"]
    assert "secret-header" not in json.dumps(body)
    # stdio 条目的 env 值同样只是名。
    stdio = {entry["name"]: entry for entry in body["servers"]}["stdio_demo"]
    assert stdio["env_keys"] == ["MCP_DEMO_TOKEN"]
    assert "demo-token" not in json.dumps(body)


def test_url_token_is_hidden_from_non_admins(client, mcp_dirs, make_key):
    """地址 query 里的 token 不能随一次只读列表出去。"""
    managed, _market = mcp_dirs
    _http_entry(managed)
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"

    body = client.get("/api/v1/mcp/servers").json()
    assert "secret-token" not in json.dumps(body)


# ---------------------------------------------------------------------------
# 市场接口
# ---------------------------------------------------------------------------


def test_market_list_hides_command_and_url_from_non_admins(client, mcp_dirs, make_key):
    """市场列表与清单接口同口径——同一个「列出可扩展单元」的接口不该一个给一个不给。"""
    _managed, market = mcp_dirs
    _write_entry(market, "stdio_demo")
    _http_entry(market)
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"

    body = client.get("/api/v1/mcp/market").json()
    items = {item["name"]: item for item in body["entries"]}
    assert items["stdio_demo"]["command"] == ""
    assert items["stdio_demo"]["args"] == []
    assert items["remote_echo"]["url"] == ""
    # 传输类型照旧可见。
    assert items["remote_echo"]["transport"] == "http"


def test_market_list_shows_command_and_url_to_platform_admins(
    client, mcp_dirs, platform_admin_key
):
    _managed, market = mcp_dirs
    _http_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    body = client.get("/api/v1/mcp/market").json()
    item = {entry["name"]: entry for entry in body["entries"]}["remote_echo"]
    assert item["url"].startswith("https://mcp.example.com/mcp")
    assert item["header_keys"] == ["Authorization"]
    assert "secret-header" not in json.dumps(body)


# ---------------------------------------------------------------------------
# 清单本身
# ---------------------------------------------------------------------------


def test_http_entry_can_be_installed_and_resolved(client, mcp_dirs, platform_admin_key):
    """http 传输的服务器也能装进受管目录（投放 ≠ 执行，但装得上）。"""
    managed, market = mcp_dirs
    _http_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    response = client.post("/api/v1/mcp/servers/remote_echo/install")
    assert response.status_code == 200, response.text
    assert (managed / "remote_echo" / "mcp.json").is_file()
    assert response.json()["transport"] == "http"


def test_entry_without_command_and_url_is_skipped(client, mcp_dirs):
    """command 与 url 都为空 = 配错了：这条清单被跳过，不该把列表接口打成 500。"""
    managed, _market = mcp_dirs
    _installed(managed, "broken_one", command="", args=[], url="")
    _installed(managed, "good_one")

    response = client.get("/api/v1/mcp/servers")
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["servers"]] == ["good_one"]
