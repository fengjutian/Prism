"""MCP 市场包上传（zip）：投放是平台超管专用，且必须挡住 zip-slip。

这里守的是两条边界：

- **权限边界**：一条 `mcp.json` 里的 `command` 就是一次任意进程启动，
  所以「往市场里投放包」必须是平台超管（`is_platform_admin`），不能是
  租户管理员的 `write:tools`；
- **路径边界**：包里写 `../../evil.txt` 不能写到市场目录外面去——
  `zipfile.extractall` 的 zip-slip 漏洞就在这儿。

市场目录用 `tmp_path` 隔离，并给每个用例**独立的目录名**——两个用例共用一个
目录会互相删文件，症状是「文件读不出来」，看着像代码坏了。
"""

from __future__ import annotations

import io
import json
import zipfile
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ApiKey
from app.services.identity.api_keys import ApiKeyService

MANIFEST = {
    "name": "market_demo",
    "description": "市场示例 MCP 服务器",
    "command": "node",
    "args": ["server.js"],
    "env": {"TOKEN": "s3cret"},
    "timeout_seconds": 15,
}


def _zip_with(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for arcname, content in entries.items():
            archive.writestr(arcname, content)
    return buffer.getvalue()


def _zip_with_symlink() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("market_demo/mcp.json", json.dumps(MANIFEST))
        info = zipfile.ZipInfo("market_demo/evil-link")
        # 0o120777：符号链接的 Unix 权限位
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        archive.writestr(info, "/etc/passwd")
    return buffer.getvalue()


@pytest.fixture
def market_dirs(tmp_path):
    """市场目录与受管目录，各用一个独立子目录。"""
    market = tmp_path / "mcp-market"
    servers = tmp_path / "mcp-servers"
    market.mkdir()
    servers.mkdir()
    original_market = settings.mcp_market_dir
    original_servers = settings.mcp_server_dir
    settings.mcp_market_dir = str(market)
    settings.mcp_server_dir = str(servers)
    yield market, servers
    settings.mcp_market_dir = original_market
    settings.mcp_server_dir = original_servers


@pytest.fixture
def platform_admin_key(admin_auth):
    """一把**平台超管**密钥。

    `ApiKeyService.create` 不给这个开关——它是给引导/运维用的，
    所以这里直接改库里的标记。

    显式依赖 `admin_auth`：那个 fixture 会设置请求头 Authorization，
    必须在它**之后**再换成超管密钥，否则头会被盖回普通 admin。
    """

    def _factory() -> str:
        name = f"platform-admin-mcp-{uuid4().hex[:8]}"
        with SessionLocal() as db:
            _, raw = ApiKeyService(db).create(name=name, role="admin")
            record = db.scalar(select(ApiKey).where(ApiKey.name == name))
            assert record is not None
            record.is_platform_admin = True
            db.commit()
        return raw

    return _factory


def _upload(client, payload: bytes, filename: str = "demo.zip"):
    return client.post(
        "/api/v1/mcp/market/upload",
        files={"file": (filename, payload, "application/zip")},
    )


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_upload_publishes_to_the_market(client, market_dirs, platform_admin_key):
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    payload = _zip_with(
        {
            "market_demo/mcp.json": json.dumps(MANIFEST),
            "market_demo/server.js": "console.log('{}')\n",
        }
    )

    response = _upload(client, payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "market_demo"
    assert body["description"] == "市场示例 MCP 服务器"
    assert body["installed"] is False
    assert (market / "market_demo" / "mcp.json").is_file()

    # 进了市场就该能被市场列表看到
    listed = client.get("/api/v1/mcp/market").json()
    assert [item["name"] for item in listed["entries"]] == ["market_demo"]


def test_upload_accepts_manifest_at_package_root(client, market_dirs, platform_admin_key):
    """mcp.json 放在包根目录也算数（不要求必须有一层子目录）。"""
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    payload = _zip_with({"mcp.json": json.dumps(MANIFEST)})

    response = _upload(client, payload)
    assert response.status_code == 201, response.text
    assert (market / "market_demo" / "mcp.json").is_file()


def test_upload_uses_manifest_name_as_directory_name(client, market_dirs, platform_admin_key):
    """包里的目录名可以随便起，市场目录名以清单里的 name 为准。

    这条规则的意义：装进市场后「目录名 == 服务器名」必须成立，
    否则 `load_manifest` 会拒绝，市场里就会出现一条谁也读不出来的条目。
    """
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    payload = _zip_with({"whatever-dir/mcp.json": json.dumps(MANIFEST)})

    response = _upload(client, payload)
    assert response.status_code == 201, response.text
    assert (market / "market_demo" / "mcp.json").is_file()
    assert not (market / "whatever-dir").exists()


def test_upload_does_not_install_the_server(client, market_dirs, platform_admin_key):
    """投放 ≠ 执行：上传完服务器还没进受管目录。"""
    _market, servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    payload = _zip_with({"market_demo/mcp.json": json.dumps(MANIFEST)})

    assert _upload(client, payload).status_code == 201
    assert not (servers / "market_demo").exists()


# ---------------------------------------------------------------------------
# 权限边界
# ---------------------------------------------------------------------------


def test_tenant_admin_cannot_upload(client, market_dirs):
    """租户管理员有全部权限点，但投放可执行包不等于宿主级代码执行。"""
    market, _servers = market_dirs
    payload = _zip_with({"market_demo/mcp.json": json.dumps(MANIFEST)})

    response = _upload(client, payload)
    assert response.status_code == 403, response.text
    assert not (market / "market_demo").exists()


def test_viewer_cannot_upload(client, market_dirs, make_key):
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    payload = _zip_with({"market_demo/mcp.json": json.dumps(MANIFEST)})

    response = _upload(client, payload)
    assert response.status_code == 403, response.text
    assert not (market / "market_demo").exists()


# ---------------------------------------------------------------------------
# 包本身的校验
# ---------------------------------------------------------------------------


def test_upload_rejects_path_traversal(client, market_dirs, platform_admin_key):
    """zip-slip：包里写 `../../evil.txt` 不能写到市场目录外面去。"""
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    payload = _zip_with(
        {
            "market_demo/mcp.json": json.dumps(MANIFEST),
            "../../evil.txt": "pwned",
        }
    )

    response = _upload(client, payload)
    assert response.status_code == 422, response.text
    assert not (market.parent / "evil.txt").exists()
    assert not (market / "market_demo").exists()


def test_upload_rejects_symlink_member(client, market_dirs, platform_admin_key):
    """符号链接成员解出来就是个指向别处的链接，直接拒绝。"""
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    response = _upload(client, _zip_with_symlink())
    assert response.status_code == 422, response.text
    assert not (market / "market_demo").exists()


def test_upload_rejects_non_zip(client, market_dirs, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    response = _upload(client, b"not a zip")
    assert response.status_code == 422, response.text


def test_upload_rejects_empty_payload(client, market_dirs, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    response = _upload(client, b"")
    assert response.status_code == 422, response.text


def test_upload_rejects_package_without_manifest(client, market_dirs, platform_admin_key):
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    payload = _zip_with({"market_demo/readme.md": "没有清单\n"})

    response = _upload(client, payload)
    assert response.status_code == 422, response.text
    assert not (market / "market_demo").exists()


def test_upload_rejects_invalid_manifest_and_rolls_back(client, market_dirs, platform_admin_key):
    """清单不合法（缺 command）时不能留下半个目录。"""
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    broken = {key: value for key, value in MANIFEST.items() if key != "command"}
    payload = _zip_with({"market_demo/mcp.json": json.dumps(broken)})

    response = _upload(client, payload)
    assert response.status_code == 422, response.text
    assert not (market / "market_demo").exists()


def test_upload_rejects_invalid_server_name(client, market_dirs, platform_admin_key):
    """服务器名同时是目录名，非法名字（路径穿越）必须挡住。"""
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    bad = dict(MANIFEST)
    bad["name"] = "../escape"
    payload = _zip_with({"market_demo/mcp.json": json.dumps(bad)})

    response = _upload(client, payload)
    assert response.status_code == 422, response.text
    assert not (market.parent / "escape").exists()


def test_upload_conflicts_with_existing_name(client, market_dirs, platform_admin_key):
    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    payload = _zip_with({"market_demo/mcp.json": json.dumps(MANIFEST)})

    assert _upload(client, payload).status_code == 201
    again = _upload(client, payload)
    assert again.status_code == 409, again.text


def test_upload_rejects_oversized_package(client, market_dirs, platform_admin_key, monkeypatch):
    """体积上限：包本身超限就拒。"""
    from app.services.integrations import mcp_market

    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    monkeypatch.setattr(mcp_market, "MAX_MARKET_PACKAGE_BYTES", 16)
    payload = _zip_with({"market_demo/mcp.json": json.dumps(MANIFEST)})

    response = _upload(client, payload)
    assert response.status_code == 413, response.text
    assert not (market / "market_demo").exists()


def test_upload_rejects_too_many_files(client, market_dirs, platform_admin_key, monkeypatch):
    """解压炸弹：几万个空文件也要挡住。"""
    from app.services.integrations import mcp_market

    market, _servers = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    monkeypatch.setattr(mcp_market, "MAX_MARKET_PACKAGE_FILES", 2)
    payload = _zip_with(
        {
            "market_demo/mcp.json": json.dumps(MANIFEST),
            "market_demo/a.txt": "a",
            "market_demo/b.txt": "b",
            "market_demo/c.txt": "c",
        }
    )

    response = _upload(client, payload)
    assert response.status_code == 413, response.text
    assert not (market / "market_demo").exists()
