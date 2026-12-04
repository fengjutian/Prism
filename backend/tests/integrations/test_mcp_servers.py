"""MCP 服务器管理：清单合并、市场安装/卸载、权限边界、环境隔离、池指纹。

这里守的是两条线：

1. **权限边界**：一条 ``mcp.json`` 里的 ``command`` 就是一次任意进程启动，
   所以安装 / 卸载只给平台超管；租户管理员只能看清单、只能引用服务器名。
2. **环境边界**：MCP 子进程拿不到宿主的敏感环境变量（数据库连接串、模型密钥）。

受管目录与市场目录都用 ``tmp_path`` 隔离，并给每个用例独立的目录名——
两个用例共用一个目录会互相删文件，症状像「文件读不出来」，看着像代码坏了。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import McpServerConfig, settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ApiKey
from app.services.identity.api_keys import ApiKeyService
from app.services.integrations.mcp_client import build_subprocess_env
from app.services.integrations.mcp_market import discover_market, find_market_entry, install, uninstall
from app.services.integrations.mcp_pool import McpPool
from app.services.integrations.mcp_servers import (
    McpServerSpec,
    fingerprint_of,
    list_mcp_servers,
    resolve_mcp_server,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mcp_echo_server.py"


def _mount_mcp_router() -> None:
    """把 MCP 路由挂到主应用上。

    集成时 ``app/main.py`` 会统一注册这个 router；在那之前测试也得能打到
    这些端点，所以在测试模块里挂一次。已经挂过就跳过，避免重复注册。
    """
    from app.api.v1.tools.mcp_servers import router as mcp_router
    from app.main import app as fastapi_app

    paths = {getattr(route, "path", "") for route in fastapi_app.routes}
    if "/api/v1/mcp/market" in paths:
        return
    fastapi_app.include_router(mcp_router)


_mount_mcp_router()


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture
def mcp_dirs(tmp_path, monkeypatch):
    """受管目录与市场目录，各用一个独立子目录。

    顺带把 ``settings.mcp_servers`` 清空：清单合并的用例要能断言
    「环境变量来源 + 已安装来源」两条腿各自的效果。
    """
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
    """一把**平台超管**密钥。

    ``ApiKeyService.create`` 不给这个开关——它是给引导 / 运维用的，
    所以这里直接改库里的标记。

    显式依赖 ``admin_auth``：那个 fixture 会设置请求头 Authorization，
    必须在它**之后**再换成超管密钥，否则头会被盖回普通 admin。
    """

    def _factory() -> str:
        with SessionLocal() as db:
            _, raw = ApiKeyService(db).create(name="platform-admin-mcp", role="admin")
            record = db.scalar(select(ApiKey).where(ApiKey.name == "platform-admin-mcp"))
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
    (entry / "mcp.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return entry


# ---------------------------------------------------------------------------
# 清单合并
# ---------------------------------------------------------------------------


def test_env_and_installed_servers_are_merged(mcp_dirs, monkeypatch):
    """两个来源取并集：环境变量声明的 + 已安装目录里的。"""
    managed, _market = mcp_dirs
    monkeypatch.setattr(
        settings,
        "mcp_servers",
        {"env_one": McpServerConfig(command="python", args=["-m", "srv"])},
    )
    installed = managed / "installed_one"
    installed.mkdir()
    (installed / "mcp.json").write_text(
        json.dumps({"name": "installed_one", "command": "python"}), encoding="utf-8"
    )

    servers = {spec.name: spec for spec in list_mcp_servers()}

    assert set(servers) == {"env_one", "installed_one"}
    assert servers["env_one"].source == "env"
    assert servers["installed_one"].source == "installed"


def test_installed_wins_when_names_collide(mcp_dirs, monkeypatch):
    """同名冲突：已安装的优先。"""
    managed, _market = mcp_dirs
    monkeypatch.setattr(
        settings,
        "mcp_servers",
        {"echo": McpServerConfig(command="python", args=["-m", "old"])},
    )
    installed = managed / "echo"
    installed.mkdir()
    (installed / "mcp.json").write_text(
        json.dumps({"name": "echo", "command": "python", "args": ["-m", "new"]}),
        encoding="utf-8",
    )

    spec = resolve_mcp_server("echo")

    assert spec is not None
    assert spec.source == "installed"
    assert spec.args == ["-m", "new"]


def test_broken_manifests_are_skipped(mcp_dirs):
    """坏清单只让自己消失，不影响其它条目。"""
    managed, _market = mcp_dirs

    empty_command = managed / "empty_command"
    empty_command.mkdir()
    (empty_command / "mcp.json").write_text(
        json.dumps({"name": "empty_command", "command": "  "}), encoding="utf-8"
    )

    mismatched = managed / "dir_name"
    mismatched.mkdir()
    (mismatched / "mcp.json").write_text(
        json.dumps({"name": "other_name", "command": "python"}), encoding="utf-8"
    )

    broken_json = managed / "broken_json"
    broken_json.mkdir()
    (broken_json / "mcp.json").write_text("{not json", encoding="utf-8")

    good = managed / "good"
    good.mkdir()
    (good / "mcp.json").write_text(
        json.dumps({"name": "good", "command": "python"}), encoding="utf-8"
    )

    assert [spec.name for spec in list_mcp_servers()] == ["good"]


def test_unknown_server_resolves_to_none(mcp_dirs):
    assert resolve_mcp_server("nope") is None


# ---------------------------------------------------------------------------
# 市场：安装 / 卸载
# ---------------------------------------------------------------------------


def test_install_copies_entry_into_managed_dir(mcp_dirs):
    """安装 = 把市场条目复制进受管目录。"""
    managed, market = mcp_dirs
    _write_entry(market, "echo")

    spec = install("echo")

    assert (managed / "echo" / "mcp.json").is_file()
    # 目录名必须与清单里的 name 一致
    assert json.loads((managed / "echo" / "mcp.json").read_text(encoding="utf-8"))["name"] == "echo"
    assert spec.source == "installed"
    assert resolve_mcp_server("echo") is not None


def test_install_unknown_server_returns_404(mcp_dirs):
    with pytest.raises(AppError) as excinfo:
        install("nope")
    assert excinfo.value.status_code == 404


def test_uninstall_removes_the_entry(mcp_dirs):
    managed, market = mcp_dirs
    _write_entry(market, "echo")
    install("echo")

    uninstall("echo")

    assert not (managed / "echo").exists()
    assert resolve_mcp_server("echo") is None
    with pytest.raises(AppError) as excinfo:
        uninstall("echo")
    assert excinfo.value.status_code == 404


def test_uninstall_rejects_env_declared_server(mcp_dirs, monkeypatch):
    """环境变量声明的服务器不可卸载：删受管目录对它没有意义。"""
    monkeypatch.setattr(
        settings, "mcp_servers", {"echo": McpServerConfig(command="python")}
    )

    with pytest.raises(AppError) as excinfo:
        uninstall("echo")

    assert excinfo.value.status_code == 409
    assert "MCP_SERVERS" in excinfo.value.message


# ---------------------------------------------------------------------------
# 路径安全
# ---------------------------------------------------------------------------


def test_install_rejects_path_traversal_name(mcp_dirs):
    """名字带路径分隔符 / 相对路径 ⇒ 拒绝，不许写出受管目录。"""
    managed, market = mcp_dirs
    _write_entry(market, "echo")

    for bad in ("../../evil", "..", "a/b", ".hidden"):
        with pytest.raises(AppError) as excinfo:
            install(bad)
        assert excinfo.value.status_code == 422, bad

    assert not (managed.parent / "evil").exists()


def test_market_directory_with_dots_is_not_an_entry(mcp_dirs):
    """目录名带 ".." 的条目不算市场条目（名字规则本身就挡住了）。"""
    _managed, market = mcp_dirs
    entry = market / "..evil"
    entry.mkdir()
    (entry / "mcp.json").write_text(
        json.dumps({"name": "..evil", "command": "python"}), encoding="utf-8"
    )

    assert find_market_entry("..evil") is None
    assert [item.name for item in discover_market()] == []


def test_market_entry_symlinked_outside_root_is_rejected(mcp_dirs, tmp_path):
    """符号链接指向市场根外 ⇒ 不算条目，装不了。"""
    _managed, market = mcp_dirs
    outside = tmp_path / "outside"
    outside.mkdir()
    _write_entry(outside, "evil")
    link = market / "evil"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:  # pragma: no cover - Windows 上需要开发者模式
        pytest.skip("当前环境不允许创建符号链接")

    assert find_market_entry("evil") is None
    with pytest.raises(AppError) as excinfo:
        install("evil")
    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------------
# 权限
# ---------------------------------------------------------------------------


def test_tenant_admin_cannot_install(client, mcp_dirs):
    """租户管理员有 write:tools，但那不该等于宿主级代码执行。"""
    managed, market = mcp_dirs
    _write_entry(market, "echo")

    response = client.post("/api/v1/mcp/servers/echo/install")

    assert response.status_code == 403, response.text
    assert not (managed / "echo").exists()


def test_tenant_admin_cannot_uninstall(client, mcp_dirs):
    managed, market = mcp_dirs
    _write_entry(market, "echo")
    install("echo")

    response = client.delete("/api/v1/mcp/servers/echo")

    assert response.status_code == 403, response.text
    assert (managed / "echo").exists()


def test_platform_admin_can_install_and_uninstall(client, mcp_dirs, platform_admin_key):
    managed, market = mcp_dirs
    _write_entry(market, "echo")
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    response = client.post("/api/v1/mcp/servers/echo/install")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "echo"
    assert body["source"] == "installed"
    assert (managed / "echo" / "mcp.json").is_file()

    removed = client.delete("/api/v1/mcp/servers/echo")

    assert removed.status_code == 204, removed.text
    assert not (managed / "echo").exists()


def test_install_twice_conflicts(client, mcp_dirs, platform_admin_key):
    _managed, market = mcp_dirs
    _write_entry(market, "echo")
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    assert client.post("/api/v1/mcp/servers/echo/install").status_code == 200
    again = client.post("/api/v1/mcp/servers/echo/install")

    assert again.status_code == 409, again.text


def test_viewer_can_list_but_not_install(client, mcp_dirs, make_key):
    _managed, market = mcp_dirs
    _write_entry(market, "echo")
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"

    assert client.get("/api/v1/mcp/servers").status_code == 200
    assert client.get("/api/v1/mcp/market").status_code == 200
    response = client.post("/api/v1/mcp/servers/echo/install")
    assert response.status_code == 403, response.text


def test_install_is_audited(client, mcp_dirs, platform_admin_key):
    _managed, market = mcp_dirs
    _write_entry(market, "echo")
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    client.post("/api/v1/mcp/servers/echo/install")

    audits = client.get("/api/v1/audit-logs", params={"action": "mcp.server.install"}).json()
    assert audits["total"] == 1
    assert audits["items"][0]["resource"] == "mcp:echo"


# ---------------------------------------------------------------------------
# 清单与市场接口
# ---------------------------------------------------------------------------


def test_server_listing_hides_env_values(client, mcp_dirs, monkeypatch):
    """清单只给环境变量的**名**，值是凭据。"""
    monkeypatch.setattr(
        settings,
        "mcp_servers",
        {
            "echo": McpServerConfig(
                command="python", env={"MCP_SECRET_TOKEN": "super-secret-value"}
            )
        },
    )

    response = client.get("/api/v1/mcp/servers")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["servers"][0]["env_keys"] == ["MCP_SECRET_TOKEN"]
    assert "super-secret-value" not in response.text


def test_market_listing_marks_installed(client, mcp_dirs, platform_admin_key):
    _managed, market = mcp_dirs
    _write_entry(market, "echo")
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/mcp/servers/echo/install")

    entries = client.get("/api/v1/mcp/market").json()["entries"]

    assert [entry["name"] for entry in entries] == ["echo"]
    assert entries[0]["installed"] is True


def test_preview_lists_tools_without_registering(client, mcp_dirs, platform_admin_key):
    """预览只列工具，不写数据库、不注册。"""
    _managed, market = mcp_dirs
    _write_entry(market, "echo")
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/mcp/servers/echo/install")

    response = client.post("/api/v1/mcp/servers/echo/tools/preview")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["server"] == "echo"
    assert "echo" in {tool["name"] for tool in body["tools"]}

    registered = {tool["name"] for tool in client.get("/api/v1/tools").json()["items"]}
    assert "echo.echo" not in registered


def test_installed_server_can_be_synced_by_tenant_admin(
    client, mcp_dirs, platform_admin_key, make_key
):
    """装了的新服务器，租户管理员也能 sync（引用，不是写命令行）。"""
    _managed, market = mcp_dirs
    _write_entry(market, "echo")
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/mcp/servers/echo/install")

    client.headers["Authorization"] = f"Bearer {make_key('admin')}"
    response = client.post("/api/v1/mcp/servers/echo/sync")

    assert response.status_code == 200, response.text
    assert "echo.echo" in {tool["name"] for tool in response.json()["registered"]}


# ---------------------------------------------------------------------------
# 环境隔离
# ---------------------------------------------------------------------------


def test_subprocess_env_excludes_host_secrets(monkeypatch):
    """宿主敏感变量不进子进程；PATH 必须在。"""
    monkeypatch.setenv("OAOS_TEST_SECRET", "super-secret-value")
    monkeypatch.setenv("OAOS_TEST_DB_URL", "sqlite:///should-not-leak")

    env = build_subprocess_env({})

    assert "OAOS_TEST_SECRET" not in env
    assert "OAOS_TEST_DB_URL" not in env
    assert env.get("PATH")


def test_declared_and_inherited_env_are_passed(monkeypatch):
    """服务器自己声明的 env 与运维点名的继承变量都要在。"""
    monkeypatch.setenv("OAOS_TEST_INHERIT", "inherited-value")
    monkeypatch.setattr(settings, "mcp_inherit_env", "OAOS_TEST_INHERIT")

    env = build_subprocess_env({"OAOS_TEST_DECLARED": "declared-value"})

    assert env["OAOS_TEST_INHERIT"] == "inherited-value"
    assert env["OAOS_TEST_DECLARED"] == "declared-value"


def test_child_process_only_sees_whitelisted_env(monkeypatch):
    """真起一个子进程看它到底能看见什么。"""
    monkeypatch.setenv("OAOS_TEST_SECRET", "super-secret-value")
    monkeypatch.setenv("OAOS_TEST_INHERIT", "inherited-value")
    monkeypatch.setattr(settings, "mcp_inherit_env", "OAOS_TEST_INHERIT")

    env = build_subprocess_env({"OAOS_TEST_DECLARED": "declared-value"})

    result = subprocess.run(
        [sys.executable, "-c", "import json,os;print(json.dumps(dict(os.environ)))"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    child = json.loads(result.stdout)

    assert "OAOS_TEST_SECRET" not in child
    assert child.get("PATH")
    assert child["OAOS_TEST_INHERIT"] == "inherited-value"
    assert child["OAOS_TEST_DECLARED"] == "declared-value"


def test_mcp_client_passes_restricted_env_to_the_child():
    """客户端起进程时用的就是隔离后的环境，而不是 os.environ。"""
    from app.services.integrations.mcp_client import McpStdioClient

    client = McpStdioClient(command="python", env={"A": "1"})

    assert client._env == {"A": "1"}
    # 客户端不再把 os.environ 整个塞进去
    assert "PATH" not in client._env


# ---------------------------------------------------------------------------
# 池指纹
# ---------------------------------------------------------------------------


def test_fingerprint_changes_with_config():
    first = McpServerConfig(command="python", args=["-m", "srv"])
    same = McpServerConfig(command="python", args=["-m", "srv"])
    other = McpServerConfig(command="python", args=["-m", "other"])

    assert fingerprint_of(first) == fingerprint_of(same)
    assert fingerprint_of(first) != fingerprint_of(other)


def test_fingerprint_is_same_for_spec_and_config():
    """清单来源与环境变量来源算出来的指纹必须一致，否则连接会白重连。"""
    config = McpServerConfig(command="python", args=["-m", "srv"], env={"A": "1"})
    spec = McpServerSpec(
        name="srv",
        description="",
        command="python",
        args=["-m", "srv"],
        env={"A": "1"},
        timeout_seconds=10.0,
    )

    assert fingerprint_of(config) == fingerprint_of(spec)


def test_pool_reuses_connection_for_same_config():
    async def scenario():
        pool = McpPool(idle_seconds=60)
        config = McpServerConfig(command=sys.executable, args=[str(FIXTURE)], timeout_seconds=20)
        try:
            async with pool.session("echo", config, timeout=10) as client:
                await client.call_tool("echo", {"text": "a"})
            async with pool.session("echo", config, timeout=10) as client:
                await client.call_tool("echo", {"text": "b"})
            return pool.spawn_count
        finally:
            await pool.close_all()

    assert asyncio.run(scenario()) == 1


def test_pool_reconnects_when_config_changes():
    """同名服务器改了命令行 ⇒ 不是同一条连接，必须重连。"""
    async def scenario():
        pool = McpPool(idle_seconds=60)
        first = McpServerConfig(command=sys.executable, args=[str(FIXTURE)], timeout_seconds=20)
        second = McpServerConfig(
            command=sys.executable, args=[str(FIXTURE), "--changed"], timeout_seconds=20
        )
        try:
            async with pool.session("echo", first, timeout=10) as client:
                await client.call_tool("echo", {"text": "a"})
            async with pool.session("echo", second, timeout=10) as client:
                result = await client.call_tool("echo", {"text": "b"})
            return pool.spawn_count, result.text()
        finally:
            await pool.close_all()

    spawns, text = asyncio.run(scenario())

    assert spawns == 2
    assert text == "b"


def test_pool_reset_clears_every_fingerprint_of_a_server():
    """reset 按服务器名匹配：该服务器在池里的所有指纹都要清掉。"""
    async def scenario():
        pool = McpPool(idle_seconds=60)
        first = McpServerConfig(command=sys.executable, args=[str(FIXTURE)], timeout_seconds=20)
        second = McpServerConfig(
            command=sys.executable, args=[str(FIXTURE), "--changed"], timeout_seconds=20
        )
        try:
            async with pool.session("echo", first, timeout=10) as client:
                await client.call_tool("echo", {"text": "a"})
            async with pool.session("echo", second, timeout=10) as client:
                await client.call_tool("echo", {"text": "b"})
            await pool.reset("echo")
            async with pool.session("echo", first, timeout=10) as client:
                await client.call_tool("echo", {"text": "c"})
            return pool.spawn_count
        finally:
            await pool.close_all()

    assert asyncio.run(scenario()) == 3


def test_pool_reconcile_closes_connections_of_removed_servers():
    """服务器从清单里消失 ⇒ 池里那条连接关掉。"""
    async def scenario():
        pool = McpPool(idle_seconds=60)
        config = McpServerConfig(command=sys.executable, args=[str(FIXTURE)], timeout_seconds=20)
        try:
            async with pool.session("gone", config, timeout=10) as client:
                await client.call_tool("echo", {"text": "a"})
            closed = await pool.reconcile({"other"})
            return closed, pool.spawn_count
        finally:
            await pool.close_all()

    closed, _spawns = asyncio.run(scenario())

    assert closed == 1


def test_host_environment_is_not_passed_whole(monkeypatch):
    """回归护栏：客户端不再继承整个 os.environ。"""
    monkeypatch.setenv("OAOS_TEST_SECRET", "super-secret-value")
    env = build_subprocess_env({})

    assert "OAOS_TEST_SECRET" not in env
    assert os.environ.get("OAOS_TEST_SECRET") == "super-secret-value"


# ---------------------------------------------------------------------------
# 命令行可见性
# ---------------------------------------------------------------------------


def test_command_line_is_only_visible_to_platform_admin(
    client, mcp_dirs, make_key, platform_admin_key
):
    """命令行是宿主机的可执行文件与路径，只给平台超管看。

    口径与插件目录一致（`PluginRead` 里压根没有 `command` 字段）。
    """
    _managed, market = mcp_dirs
    _write_entry(market, "echo")
    admin_raw = platform_admin_key()
    client.headers["Authorization"] = f"Bearer {admin_raw}"
    client.post("/api/v1/mcp/servers/echo/install")

    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    body = client.get("/api/v1/mcp/servers").json()
    assert body["servers"][0]["command"] == ""
    assert body["servers"][0]["args"] == []
    # 名字与来源仍然可见——它们是清单，不是凭据。
    assert body["servers"][0]["name"] == "echo"
    assert body["servers"][0]["source"] == "installed"

    client.headers["Authorization"] = f"Bearer {admin_raw}"
    body = client.get("/api/v1/mcp/servers").json()
    assert body["servers"][0]["command"] == sys.executable
    assert body["servers"][0]["args"] == [str(FIXTURE)]
