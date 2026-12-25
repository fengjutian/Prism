"""插件市场：浏览只读，安装/上传只给平台超管。

这里守的是一条**权限边界**：一条 plugin.json 里的 `command` 就是一次
任意进程启动，所以安装插件的权限不能是租户管理员的 `write:tools`，
必须是平台超管（`is_platform_admin`）。

市场目录与插件目录都用 `tmp_path` 隔离，并给每个用例**独立的目录名**——
两个用例共用一个目录会互相删文件，症状是「文件读不出来」，看着像代码坏了。
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
import yaml
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import ApiKey
from app.services.identity.api_keys import ApiKeyService

MANIFEST = {
    "name": "market_demo",
    "description": "市场里的示例插件",
    "version": "1.0.0",
    "input_schema": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    },
    "permissions": ["read:text"],
    "command": ["python", "main.py"],
    "market": {
        "title": "市场示例插件",
        "author": "运维组",
        "category": "demo",
        "tags": ["示例", "demo"],
        "summary": "用来验证市场流程的插件",
    },
}


def _write_entry(directory: Path, name: str = "market_demo") -> Path:
    entry = directory / name
    entry.mkdir(parents=True, exist_ok=True)
    manifest = dict(MANIFEST)
    manifest["name"] = name
    (entry / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (entry / "main.py").write_text("print('{}')\n", encoding="utf-8")
    return entry


def _write_v3_entry(directory: Path, name: str = "market_v3", version: str = "1.0.0") -> Path:
    entry = directory / name
    entry.mkdir(parents=True, exist_ok=True)
    manifest = {
        "apiVersion": "prism.plugin/v3",
        "id": name,
        "version": version,
        "name": {"zh": "市场 v3", "en": "Market v3"},
        "description": "v3 市场示例",
        "author": {"name": "运维组"},
        "market": {
            "title": "v3 示例插件",
            "author": "运维组",
            "category": "demo",
            "tags": ["v3", "demo"],
            "summary": "验证 v3 市场流程",
        },
        "runtime": {"entrypoint": "main"},
        "components": {"tools": ["tools/echo.yaml"]},
    }
    tool = {
        "id": "echo",
        "entry": "tools/echo.py",
        "class": "EchoTool",
        "input_schema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    }
    files = {
        "manifest.yaml": yaml.safe_dump(manifest, sort_keys=False),
        "main.py": "from prism_plugin import Plugin\n\nif __name__ == '__main__':\n    Plugin().run()\n",
        "tools/echo.yaml": yaml.safe_dump(tool, sort_keys=False),
        "tools/echo.py": (
            "from prism_plugin import Tool\n\n\n"
            "class EchoTool(Tool):\n"
            "    def invoke(self, arguments, config, context):\n"
            "        return {'echo': arguments.get('text', '')}\n"
        ),
    }
    for relative, content in files.items():
        target = entry / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return entry


def _zip_of(directory: Path) -> bytes:
    """把一个插件目录打成 zip。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=str(path.relative_to(directory)))
    return buffer.getvalue()


@pytest.fixture
def market_dirs(tmp_path):
    """市场目录与插件目录，各用一个独立子目录。"""
    market = tmp_path / "market"
    plugins = tmp_path / "plugins"
    market.mkdir()
    plugins.mkdir()
    original_market = settings.plugin_market_dir
    original_plugins = settings.plugin_dir
    settings.plugin_market_dir = str(market)
    settings.plugin_dir = str(plugins)
    yield market, plugins
    settings.plugin_market_dir = original_market
    settings.plugin_dir = original_plugins


@pytest.fixture
def platform_admin_key(admin_auth):
    """一把**平台超管**密钥。

    `ApiKeyService.create` 不给这个开关——它是给引导/运维用的，
    所以这里直接改库里的标记。

    显式依赖 `admin_auth`：那个 fixture 会设置请求头 Authorization，
    必须在它**之后**再换成超管密钥，否则头会被盖回普通 admin。
    """

    def _factory() -> str:
        with SessionLocal() as db:
            _, raw = ApiKeyService(db).create(name="platform-admin-market", role="admin")
            record = db.scalar(select(ApiKey).where(ApiKey.name == "platform-admin-market"))
            assert record is not None
            record.is_platform_admin = True
            db.commit()
        return raw

    return _factory


def test_market_listing_is_readable(client, market_dirs):
    market, _plugins = market_dirs
    _write_entry(market)

    response = client.get("/api/v1/tools/plugins/market")
    assert response.status_code == 200, response.text
    items = response.json()
    assert len(items) == 1
    entry = items[0]
    assert entry["id"] == "market_demo"
    assert entry["title"] == "市场示例插件"
    assert entry["author"] == "运维组"
    assert entry["category"] == "demo"
    assert entry["installed"] is False


def test_market_search_filters_by_keyword(client, market_dirs):
    market, _plugins = market_dirs
    _write_entry(market, "market_demo")
    other = market / "other_demo"
    other.mkdir()
    manifest = dict(MANIFEST)
    manifest["name"] = "other_demo"
    manifest["description"] = "另一个插件"
    # 元数据也要换掉：标题里同样带「示例」的话，搜「示例」本就该命中它
    manifest["market"] = dict(MANIFEST["market"])
    manifest["market"]["title"] = "别的插件"
    manifest["market"]["tags"] = ["别的"]
    (other / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    hits = client.get("/api/v1/tools/plugins/market", params={"q": "示例"}).json()
    assert [item["id"] for item in hits] == ["market_demo"]
    assert client.get("/api/v1/tools/plugins/market", params={"q": "查无此物"}).json() == []


def test_market_category_filter(client, market_dirs):
    market, _plugins = market_dirs
    _write_entry(market)
    assert len(client.get("/api/v1/tools/plugins/market", params={"category": "demo"}).json()) == 1
    assert client.get("/api/v1/tools/plugins/market", params={"category": "别的"}).json() == []


def test_tenant_admin_cannot_install(client, market_dirs):
    """租户管理员有 write:tools，但那不该等于宿主级代码执行。"""
    market, plugins = market_dirs
    _write_entry(market)

    response = client.post("/api/v1/tools/plugins/market/market_demo/install")
    assert response.status_code == 403, response.text
    assert not (plugins / "market_demo").exists()


def test_platform_admin_can_install(client, market_dirs, platform_admin_key):
    market, plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    response = client.post("/api/v1/tools/plugins/market/market_demo/install")
    assert response.status_code == 200, response.text
    assert (plugins / "market_demo" / "plugin.json").is_file()

    # 装上之后就该被插件目录发现到
    listed = client.get("/api/v1/tools/plugins").json()
    assert [item["name"] for item in listed] == ["market_demo"]
    assert listed[0]["installed"] is False  # 还没注册进租户的工具表


def test_install_twice_conflicts(client, market_dirs, platform_admin_key):
    market, _plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    assert client.post("/api/v1/tools/plugins/market/market_demo/install").status_code == 200
    again = client.post("/api/v1/tools/plugins/market/market_demo/install")
    assert again.status_code == 409, again.text


def test_uninstall_removes_the_directory(client, market_dirs, platform_admin_key):
    market, plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/tools/plugins/market/market_demo/install")

    response = client.delete("/api/v1/tools/plugins/market/market_demo")
    assert response.status_code == 204, response.text
    assert not (plugins / "market_demo").exists()

    missing = client.delete("/api/v1/tools/plugins/market/market_demo")
    assert missing.status_code == 404, missing.text


def test_upload_publishes_to_the_market(client, market_dirs, platform_admin_key):
    market, _plugins = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    source = market / "_src"
    _write_entry(source)
    payload = _zip_of(source)

    response = client.post(
        "/api/v1/tools/plugins/market/upload",
        files={"file": ("demo.zip", payload, "application/zip")},
    )
    assert response.status_code == 201, response.text
    assert response.json()["id"] == "market_demo"
    assert (market / "market_demo" / "plugin.json").is_file()


def test_upload_rejects_path_traversal(client, market_dirs, platform_admin_key):
    """zip-slip：包里写 `../../evil.txt` 不能写到市场目录外面。"""
    market, _plugins = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("market_demo/plugin.json", json.dumps(MANIFEST))
        archive.writestr("../../evil.txt", "pwned")
    payload = buffer.getvalue()

    response = client.post(
        "/api/v1/tools/plugins/market/upload",
        files={"file": ("demo.zip", payload, "application/zip")},
    )
    assert response.status_code == 422, response.text
    assert not (market.parent / "evil.txt").exists()


def test_upload_rejects_non_zip(client, market_dirs, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    response = client.post(
        "/api/v1/tools/plugins/market/upload",
        files={"file": ("demo.zip", b"not a zip", "application/zip")},
    )
    assert response.status_code == 422, response.text


def test_viewer_can_browse_but_not_install(client, market_dirs, make_key):
    market, _plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"

    assert client.get("/api/v1/tools/plugins/market").status_code == 200
    response = client.post("/api/v1/tools/plugins/market/market_demo/install")
    assert response.status_code == 403, response.text


def test_install_rejects_unknown_plugin(client, market_dirs, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    response = client.post("/api/v1/tools/plugins/market/nope/install")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# 版本与升级
# ---------------------------------------------------------------------------


def _set_version(directory: Path, version: str) -> None:
    """改写一个插件目录清单里的版本号。"""
    path = directory / "plugin.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["version"] = version
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def test_market_entry_reports_installed_version(client, market_dirs, platform_admin_key):
    market, _plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/tools/plugins/market/market_demo/install")

    entry = client.get("/api/v1/tools/plugins/market/market_demo").json()
    assert entry["installed"] is True
    assert entry["installed_version"] == "1.0.0"
    assert entry["upgrade_available"] is False


def test_market_entry_marks_upgrade_available(client, market_dirs, platform_admin_key):
    market, _plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/tools/plugins/market/market_demo/install")

    _set_version(market / "market_demo", "1.2.0")
    entry = client.get("/api/v1/tools/plugins/market/market_demo").json()
    assert entry["installed_version"] == "1.0.0"
    assert entry["upgrade_available"] is True


def test_upgrade_replaces_installed_plugin(client, market_dirs, platform_admin_key):
    market, plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/tools/plugins/market/market_demo/install")

    # 1.10.0 > 1.9.0 只在数值比较下成立，字符串比较会判反
    _set_version(market / "market_demo", "1.10.0")
    (market / "market_demo" / "main.py").write_text("print('v2')\n", encoding="utf-8")

    response = client.post("/api/v1/tools/plugins/market/market_demo/upgrade")
    assert response.status_code == 200, response.text
    assert response.json()["installed_version"] == "1.10.0"
    assert (plugins / "market_demo" / "main.py").read_text(encoding="utf-8") == "print('v2')\n"


def test_upgrade_to_same_version_conflicts(client, market_dirs, platform_admin_key):
    market, _plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/tools/plugins/market/market_demo/install")

    response = client.post("/api/v1/tools/plugins/market/market_demo/upgrade")
    assert response.status_code == 409, response.text


def test_upgrade_refuses_downgrade_without_flag(client, market_dirs, platform_admin_key):
    market, plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.post("/api/v1/tools/plugins/market/market_demo/install")

    _set_version(market / "market_demo", "0.9.0")
    refused = client.post("/api/v1/tools/plugins/market/market_demo/upgrade")
    assert refused.status_code == 409, refused.text
    assert (plugins / "market_demo" / "plugin.json").is_file()

    allowed = client.post(
        "/api/v1/tools/plugins/market/market_demo/upgrade",
        params={"allow_downgrade": True},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["installed_version"] == "0.9.0"


def test_upgrade_requires_install_first(client, market_dirs, platform_admin_key):
    market, _plugins = market_dirs
    _write_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    response = client.post("/api/v1/tools/plugins/market/market_demo/upgrade")
    assert response.status_code == 404, response.text


def test_upgrade_requires_platform_admin(client, market_dirs):
    market, _plugins = market_dirs
    _write_entry(market)

    response = client.post("/api/v1/tools/plugins/market/market_demo/upgrade")
    assert response.status_code == 403, response.text


def test_market_lists_v3_package(client, market_dirs):
    market, _plugins = market_dirs
    _write_v3_entry(market)

    response = client.get("/api/v1/tools/plugins/market")
    assert response.status_code == 200
    item = next(entry for entry in response.json() if entry["id"] == "market_v3")
    assert item["version"] == "1.0.0"
    assert item["kind"] == "tool"
    assert item["title"] == "v3 示例插件"


def test_platform_admin_can_install_v3_package(client, market_dirs, platform_admin_key):
    market, plugins = market_dirs
    _write_v3_entry(market)
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    response = client.post("/api/v1/tools/plugins/market/market_v3/install")
    assert response.status_code == 200, response.text
    assert (plugins / "market_v3" / "manifest.yaml").is_file()


def test_upload_publishes_v3_package_to_the_market(client, market_dirs, platform_admin_key):
    market, _plugins = market_dirs
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    source = market / "_src_v3"
    _write_v3_entry(source)

    response = client.post(
        "/api/v1/tools/plugins/market/upload",
        files={"file": ("v3.zip", _zip_of(source), "application/zip")},
    )
    assert response.status_code == 201, response.text
    assert response.json()["id"] == "market_v3"
    assert (market / "market_v3" / "manifest.yaml").is_file()
