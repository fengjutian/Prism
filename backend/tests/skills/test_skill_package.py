"""技能包（整包资源）的安装/卸载，以及 SkillHub 市场的搜索与上传。

这里盯住的是三件事：

1. **信任边界**：技能包是提示词 + 静态资源，所以租户级 `write:skills` 就能
   安装/上传；而**可执行文件必须被拒绝**——技能包里不该有能跑的东西。
2. **文件系统安全**：zip-slip（`../../evil.txt`）不能写到目标目录之外，
   可执行后缀也不能落盘。这两条都要真断言文件系统，不能只看 HTTP 状态码。
3. **租户隔离**：A 租户装的包，B 租户看不见、也卸不掉。

上传路由依赖 `python-multipart`，与 `main.py` 的注册方式有关；这里在测试
模块加载时把路由挂到**共享的 app** 上（`main.py` 由别的分支维护），并做
幂等判断——`main.py` 里已经注册过就不重复挂。
"""

from __future__ import annotations

import importlib.util
import io
import tempfile
import zipfile
from pathlib import Path

import pytest

from app.api.v1.tools.skill_package import router as skill_package_router
from app.api.v1.tools.skill_package_upload import router as skill_package_upload_router
from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.entities import Skill
from app.services.skills_catalog import skill_package as skill_package_service

# ---------------------------------------------------------------------------
# 路由注册（main.py 由别的分支维护，这里保证测试能打到真实路由）
# ---------------------------------------------------------------------------


def _register_routers() -> None:
    """把技能包路由挂到共享 app 上（已注册过就跳过，避免重复 operation id）。"""
    existing = {getattr(route, "path", "") for route in app.routes}
    if "/api/v1/skill-hub" not in existing:
        app.include_router(skill_package_router)
    if "/api/v1/skill-hub/upload" not in existing:
        if importlib.util.find_spec("multipart") is not None:
            app.include_router(skill_package_upload_router)
        else:  # pragma: no cover - 依赖缺失时的降级路径
            from app.api.v1.tools.skill_package_upload import unavailable_router

            app.include_router(unavailable_router)


_register_routers()


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture
def hub_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个测试一个**独立**的 hub 目录。

    hub 目录是全局共享的，不能让一个测试删掉另一个测试的条目——所以每个
    测试都用自己的 tmp_path 子目录。

    目录先建出来：这样「hub 里是空的」是一条可断言的事实，而不是
    「目录还不存在」这种没法比较的状态。
    """
    path = tmp_path / "hub"
    path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SKILL_HUB_DIR", str(path))
    return path


@pytest.fixture
def artifact_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个测试一个**独立**的产物目录（资源文件落在这里）。"""
    path = tmp_path / "artifacts"
    monkeypatch.setattr(settings, "artifact_dir", str(path))
    return path


@pytest.fixture
def staging_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把临时目录指向测试自己的目录。

    目的：zip-slip 的越界目标因此落在 tmp_path 里，测试才能**真断言**
    「目标目录之外没有文件被写出来」——否则它会写进系统临时目录，
    断言无从下手。
    """
    path = tmp_path / "staging"
    path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(path))
    return path


@pytest.fixture
def resources(hub_dir: Path, artifact_dir: Path, staging_dir: Path):
    """三个目录夹具一起用：保证测试跑在隔离的目录里。"""
    return hub_dir, artifact_dir, staging_dir


# ---------------------------------------------------------------------------
# 造包
# ---------------------------------------------------------------------------

SKILL_MD = """---
name: report-writer
description: 写周报的技能
---
写周报时先列提纲，再逐条展开。
"""


def _zip_bytes(files: dict[str, str]) -> bytes:
    """现造一个 zip。

    刻意不依赖仓库外的文件：包的内容必须由测试自己完全掌控，
    才能断言「哪些文件落了盘」。
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _package_zip(extra: dict[str, str] | None = None, prefix: str = "") -> bytes:
    """一个正常的技能包：SKILL.md + 可选资源文件。"""
    files = {f"{prefix}SKILL.md": SKILL_MD}
    for name, content in (extra or {}).items():
        files[f"{prefix}{name}"] = content
    return _zip_bytes(files)


def _upload(client, data: bytes, filename: str = "package.zip"):
    return client.post(
        "/api/v1/skill-hub/upload",
        files={"file": (filename, data, "application/zip")},
    )


def _publish(client, data: bytes, filename: str = "package.zip") -> str:
    """上传一个包并返回它的条目 id。"""
    response = _upload(client, data, filename)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _install(client, entry_id: str):
    return client.post(f"/api/v1/skill-hub/{entry_id}/install")


def test_online_install_reuses_zip_validation(client, resources, monkeypatch):
    from app.services.skills_catalog import skillhub_online

    async def download(slug, version):
        assert (slug, version) == ("report-writer", "1.0.0")
        return _package_zip()

    monkeypatch.setattr(skillhub_online, "download", download)
    response = client.post(
        "/api/v1/skillhub-online/install",
        json={
            "slug": "report-writer",
            "version": "1.0.0",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["package_source"] == "hub:skillhub-cn:report-writer:1.0.0"


def test_online_install_rejects_executable_files(client, resources, monkeypatch):
    from app.services.skills_catalog import skillhub_online

    async def download(*_args):
        return _package_zip({"scripts/launch.sh": "echo test"})

    monkeypatch.setattr(skillhub_online, "download", download)
    response = client.post(
        "/api/v1/skillhub-online/install",
        json={
            "slug": "report-writer",
            "version": "1.0.0",
        },
    )
    assert response.status_code == 422, response.text


def _skill_dir(artifact_dir: Path, tenant: str, name: str) -> Path:
    return artifact_dir / "skills" / tenant / name


# ---------------------------------------------------------------------------
# 安装
# ---------------------------------------------------------------------------


def test_install_package_creates_skill_and_writes_resources(client, resources):
    hub, artifacts, _ = resources
    entry_id = _publish(
        client,
        _package_zip({"templates/outline.md": "# 提纲\n"}),
    )
    assert entry_id == "report-writer"

    response = _install(client, entry_id)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "report-writer"
    assert body["package_source"] == f"hub:{entry_id}"
    assert body["resources"] == ["templates/outline.md"]

    # 技能正文进了数据库
    with SessionLocal() as db:
        skill = db.query(Skill).filter(Skill.name == "report-writer").one()
        assert "写周报时先列提纲" in skill.instructions
        assert skill.package_source == f"hub:{entry_id}"
        assert skill.package_dir == "skills/default/report-writer"

    # 资源文件落了盘
    written = _skill_dir(artifacts, "default", "report-writer") / "templates" / "outline.md"
    assert written.is_file()
    assert written.read_text(encoding="utf-8") == "# 提纲\n"

    # 列表里能看到
    page = client.get("/api/v1/skill-packages").json()
    assert page["total"] == 1
    assert page["items"][0]["name"] == "report-writer"
    assert page["items"][0]["resources"] == ["templates/outline.md"]


def test_install_package_without_resources_has_empty_package_dir(client, resources):
    _publish(client, _package_zip())

    response = _install(client, "report-writer")
    assert response.status_code == 201, response.text
    assert response.json()["package_dir"] == ""
    assert response.json()["resources"] == []


def test_install_package_accepts_skill_md_in_subdirectory(client, resources):
    """包根目录或它的一层子目录里放 SKILL.md 都算合法包。"""
    entry_id = _publish(
        client,
        _package_zip({"templates/outline.md": "# 提纲\n"}, prefix="my-skill/"),
    )
    assert entry_id == "report-writer"

    response = _install(client, entry_id)
    assert response.status_code == 201, response.text
    assert response.json()["resources"] == ["templates/outline.md"]


def test_install_duplicate_skill_name_conflicts(client, resources):
    """同名技能已存在 → 409，不静默覆盖。"""
    _publish(client, _package_zip())
    assert _install(client, "report-writer").status_code == 201

    response = _install(client, "report-writer")
    assert response.status_code == 409, response.text
    # 技能还在，没被覆盖
    with SessionLocal() as db:
        assert db.query(Skill).filter(Skill.name == "report-writer").count() == 1


def test_install_unknown_entry_returns_404(client, resources):
    assert _install(client, "nope").status_code == 404


def test_install_is_audited(client, resources):
    _publish(client, _package_zip())
    assert _install(client, "report-writer").status_code == 201

    logs = client.get("/api/v1/audit-logs", params={"action": "skill.package.install"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["resource"] == "skill:report-writer"
    assert logs["items"][0]["action"] == "skill.package.install"


# ---------------------------------------------------------------------------
# 可执行文件：拒绝，且不落盘
# ---------------------------------------------------------------------------


def test_package_with_executable_suffix_is_rejected_and_writes_nothing(client, resources, tmp_path):
    hub, artifacts, _ = resources

    response = _upload(client, _package_zip({"run.py": "print('pwned')\n"}))
    assert response.status_code == 422, response.text
    assert "run.py" in response.json()["error"]["message"]

    # 一个文件都不许落盘：hub 里没有条目，产物目录里也没有技能，
    # 整个 tmp_path 树里也扫不到那个 .py。
    assert list(hub.iterdir()) == []
    assert not (artifacts / "skills").exists()
    assert _stray_files(tmp_path, "run.py") == []
    with SessionLocal() as db:
        assert db.query(Skill).count() == 0


@pytest.mark.parametrize(
    "filename",
    ["run.sh", "run.bat", "run.ps1", "lib.dll", "mod.so", "app.jar", "mod.pyc"],
)
def test_executable_suffixes_are_all_rejected(client, resources, filename):
    response = _upload(client, _package_zip({filename: "x"}))
    assert response.status_code == 422, response.text


def test_install_rejects_hub_entry_containing_executable(client, resources):
    """运维直接往 hub 目录里塞可执行文件时，安装这一步必须挡住它。

    上传接口已经拦过一次，但 hub 目录是运维能直接写的地方——
    绕过 API 的路径也得有防线。
    """
    hub, artifacts, _ = resources
    entry = hub / "report-writer"
    entry.mkdir(parents=True)
    (entry / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (entry / "run.py").write_text("print('pwned')\n", encoding="utf-8")

    response = _install(client, "report-writer")
    assert response.status_code == 422, response.text
    assert "run.py" in response.json()["error"]["message"]
    assert not (artifacts / "skills").exists()
    with SessionLocal() as db:
        assert db.query(Skill).count() == 0


def test_package_with_unsupported_file_type_is_rejected(client, resources):
    hub, _, _ = resources
    response = _upload(client, _package_zip({"data.bin": "\x00\x01"}))
    assert response.status_code == 422, response.text
    assert list(hub.iterdir()) == []


def test_package_accepts_pptx_template_resource(client, resources):
    _publish(client, _package_zip({"templates/deck.pptx": "fake pptx bytes"}))
    response = _install(client, "report-writer")
    assert response.status_code == 201, response.text
    assert response.json()["resources"] == ["templates/deck.pptx"]


# ---------------------------------------------------------------------------
# zip-slip
# ---------------------------------------------------------------------------


def _stray_files(root: Path, name: str) -> list[Path]:
    """在整个目录树里找名为 name 的文件。

    用整棵树扫，而不是只查某个猜测出来的路径：越界目标落在哪一层取决于
    解压目录的深度，猜路径就等于把断言建在假设上。
    """
    return sorted(path for path in root.rglob(name) if path.is_file())


def test_zip_slip_is_rejected_and_writes_nothing_outside_target(client, resources, tmp_path):
    hub, artifacts, _ = resources

    response = _upload(client, _zip_bytes({"SKILL.md": SKILL_MD, "../../evil.txt": "owned"}))
    assert response.status_code == 422, response.text

    # 越界文件**一个都不许有**：扫整棵 tmp_path 树。
    assert _stray_files(tmp_path, "evil.txt") == []
    # hub 与产物目录里也不能有任何东西
    assert list(hub.iterdir()) == []
    assert not (artifacts / "skills").exists()


def test_zip_slip_after_a_valid_member_is_rejected(client, resources, tmp_path):
    """坏成员排在好成员后面时，同样一个文件都不许落盘。

    如果实现是「边校验边写」，前面的合法文件就已经落进暂存目录了——
    这条断言把那种「写一半再报错」的行为挡住。
    """
    hub, artifacts, _ = resources

    response = _upload(
        client,
        _zip_bytes({"SKILL.md": SKILL_MD, "templates/outline.md": "# 提纲\n", "../../evil.txt": "x"}),
    )
    assert response.status_code == 422, response.text

    assert _stray_files(tmp_path, "evil.txt") == []
    assert _stray_files(tmp_path, "outline.md") == []
    assert list(hub.iterdir()) == []
    assert not (artifacts / "skills").exists()


def test_zip_slip_in_subdirectory_is_rejected(client, resources, tmp_path):
    hub, artifacts, _ = resources

    response = _upload(client, _zip_bytes({"pkg/SKILL.md": SKILL_MD, "pkg/../../evil.txt": "owned"}))
    assert response.status_code == 422, response.text

    assert _stray_files(tmp_path, "evil.txt") == []
    assert list(hub.iterdir()) == []
    assert not (artifacts / "skills").exists()


def test_zip_without_skill_md_is_rejected(client, resources):
    hub, _, _ = resources
    response = _upload(client, _zip_bytes({"readme.md": "hello"}))
    assert response.status_code == 422, response.text
    assert "SKILL.md" in response.json()["error"]["message"]
    assert list(hub.iterdir()) == []


def test_zip_member_named_dot_is_rejected_not_crashed(client, resources):
    """成员名叫 "." 的包必须被拒（422），不能变成 500。

    `safe_relative_path(".")` 在上游会抛 IndexError（`PurePosixPath(".").parts`
    是空的，取 `parts[0]` 越界）——路径判不出来就该当「不可用」，不是崩掉。
    """
    hub, _, _ = resources
    response = _upload(client, _zip_bytes({".": "x", "SKILL.md": SKILL_MD}))
    assert response.status_code == 422, response.text
    assert list(hub.iterdir()) == []


def test_non_zip_payload_is_rejected(client, resources):
    hub, _, _ = resources
    response = _upload(client, b"not a zip at all")
    assert response.status_code == 422, response.text
    assert list(hub.iterdir()) == []


# ---------------------------------------------------------------------------
# 卸载
# ---------------------------------------------------------------------------


def test_uninstall_referenced_skill_conflicts(client, resources):
    hub, artifacts, _ = resources
    _publish(client, _package_zip({"templates/outline.md": "# 提纲\n"}))
    assert _install(client, "report-writer").status_code == 201

    agent = client.post("/api/v1/agents", json={"name": "写周报的 Agent", "skill_names": ["report-writer"]})
    assert agent.status_code == 201, agent.text

    response = client.delete("/api/v1/skill-packages/report-writer")
    assert response.status_code == 409, response.text
    details = response.json()["error"]["details"]
    assert details["skill"] == "report-writer"
    assert [item["name"] for item in details["referenced_by"]] == ["写周报的 Agent"]

    # 技能与资源都还在
    assert client.get("/api/v1/skill-packages").json()["total"] == 1
    assert _skill_dir(artifacts, "default", "report-writer").is_dir()


def test_uninstall_unreferenced_skill_removes_resources(client, resources):
    hub, artifacts, _ = resources
    _publish(client, _package_zip({"templates/outline.md": "# 提纲\n"}))
    assert _install(client, "report-writer").status_code == 201
    assert _skill_dir(artifacts, "default", "report-writer").is_dir()

    response = client.delete("/api/v1/skill-packages/report-writer")
    assert response.status_code == 204, response.text

    assert client.get("/api/v1/skill-packages").json()["total"] == 0
    assert not _skill_dir(artifacts, "default", "report-writer").exists()


def test_uninstall_missing_skill_returns_404(client, resources):
    assert client.delete("/api/v1/skill-packages/nope").status_code == 404


def test_uninstall_is_audited(client, resources):
    _publish(client, _package_zip())
    assert _install(client, "report-writer").status_code == 201

    assert client.delete("/api/v1/skill-packages/report-writer").status_code == 204

    logs = client.get("/api/v1/audit-logs", params={"action": "skill.package.uninstall"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["action"] == "skill.package.uninstall"
    assert logs["items"][0]["resource"] == "skill:report-writer"


# ---------------------------------------------------------------------------
# SkillHub：搜索、详情、上传、删除
# ---------------------------------------------------------------------------


def test_hub_search_matches_keyword(client, resources):
    _publish(client, _package_zip())
    _publish(
        client,
        _zip_bytes({"SKILL.md": SKILL_MD.replace("report-writer", "sql-helper")}),
    )

    page = client.get("/api/v1/skill-hub").json()
    assert page["total"] == 2

    found = client.get("/api/v1/skill-hub", params={"q": "sql"}).json()
    assert found["total"] == 1
    assert found["items"][0]["id"] == "sql-helper"

    # 搜不到 → 空列表，不是 404
    missing = client.get("/api/v1/skill-hub", params={"q": "不存在的关键词"}).json()
    assert missing["total"] == 0
    assert missing["items"] == []


def test_hub_entry_detail_lists_resources(client, resources):
    _publish(client, _package_zip({"templates/outline.md": "# 提纲\n"}))

    response = client.get("/api/v1/skill-hub/report-writer")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "report-writer"
    assert body["description"] == "写周报的技能"
    assert body["resources"] == ["templates/outline.md"]
    assert body["installed"] is False


def test_hub_entry_detail_reports_installed_state(client, resources):
    _publish(client, _package_zip())
    assert _install(client, "report-writer").status_code == 201

    body = client.get("/api/v1/skill-hub/report-writer").json()
    assert body["installed"] is True


def test_hub_entry_detail_of_missing_entry_returns_404(client, resources):
    assert client.get("/api/v1/skill-hub/nope").status_code == 404


@pytest.mark.parametrize("entry_id", [".", "..", "%2E", "%2E%2E"])
def test_hub_entry_with_dot_segment_does_not_crash(client, resources, entry_id):
    """路径段是 "." / ".." 时**绝不能 500**。

    `safe_relative_path(".")` 在上游抛 IndexError——见
    `test_zip_member_named_dot_is_rejected_not_crashed` 的说明。
    客户端通常会把 "." 规范化掉，所以这里断言的是「不崩」这个不变量，
    而不是具体的状态码（规范化后可能落到列表路由上）。
    """
    response = client.get(f"/api/v1/skill-hub/{entry_id}")
    assert response.status_code < 500, response.text


def test_find_hub_entry_with_dot_segment_returns_none():
    """服务层：非法的条目 id 一律「找不到」，不抛异常。"""
    assert skill_package_service.find_hub_entry(".") is None
    assert skill_package_service.find_hub_entry("..") is None


def test_upload_is_audited(client, resources):
    _publish(client, _package_zip())
    logs = client.get("/api/v1/audit-logs", params={"action": "skill.hub.publish"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["action"] == "skill.hub.publish"


def test_delete_hub_entry_removes_directory(client, resources):
    hub, _, _ = resources
    _publish(client, _package_zip({"templates/outline.md": "# 提纲\n"}))
    assert (hub / "report-writer").is_dir()

    response = client.delete("/api/v1/skill-hub/report-writer")
    assert response.status_code == 204, response.text
    assert not (hub / "report-writer").exists()
    assert client.get("/api/v1/skill-hub/report-writer").status_code == 404


def test_delete_hub_entry_is_audited(client, resources):
    _publish(client, _package_zip())
    assert client.delete("/api/v1/skill-hub/report-writer").status_code == 204

    logs = client.get("/api/v1/audit-logs", params={"action": "skill.hub.delete"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["action"] == "skill.hub.delete"


def test_publish_duplicate_entry_conflicts(client, resources):
    _publish(client, _package_zip())
    response = _upload(client, _package_zip())
    assert response.status_code == 409, response.text


# ---------------------------------------------------------------------------
# 权限
# ---------------------------------------------------------------------------


def test_viewer_cannot_upload_package(client, resources, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/skill-hub/upload",
        files={"file": ("package.zip", _package_zip(), "application/zip")},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403, response.text
    # viewer 上传的东西不该进 hub
    assert list(resources[0].iterdir()) == []


def test_viewer_cannot_install_or_uninstall(client, resources, make_key):
    viewer = make_key("viewer")
    _publish(client, _package_zip())

    response = client.post(
        "/api/v1/skill-hub/report-writer/install",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403, response.text

    response = client.delete(
        "/api/v1/skill-packages/report-writer",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403, response.text


def test_viewer_cannot_delete_hub_entry(client, resources, make_key):
    viewer = make_key("viewer")
    _publish(client, _package_zip())

    response = client.delete(
        "/api/v1/skill-hub/report-writer",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403, response.text


def test_viewer_can_browse_hub(client, resources, make_key):
    viewer = make_key("viewer")
    _publish(client, _package_zip())

    response = client.get("/api/v1/skill-hub", headers={"Authorization": f"Bearer {viewer}"})
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 1


# ---------------------------------------------------------------------------
# 租户隔离
# ---------------------------------------------------------------------------


def test_other_tenant_cannot_see_or_uninstall_package(client, resources, tenant_key):
    hub, artifacts, _ = resources
    _publish(client, _package_zip({"templates/outline.md": "# 提纲\n"}))
    assert _install(client, "report-writer").status_code == 201

    other = tenant_key("tenant-b")
    headers = {"Authorization": f"Bearer {other}"}

    # B 租户看不到 A 租户装的包
    page = client.get("/api/v1/skill-packages", headers=headers).json()
    assert page["total"] == 0
    assert page["items"] == []

    # 也卸不掉（找不到 → 404，而不是 403/500）
    response = client.delete("/api/v1/skill-packages/report-writer", headers=headers)
    assert response.status_code == 404, response.text

    # A 租户的技能与资源目录都还在
    assert client.get("/api/v1/skill-packages").json()["total"] == 1
    assert _skill_dir(artifacts, "default", "report-writer").is_dir()


def test_other_tenant_installs_into_its_own_directory(client, resources, tenant_key):
    hub, artifacts, _ = resources
    _publish(client, _package_zip({"templates/outline.md": "# 提纲\n"}))

    other = tenant_key("tenant-b")
    headers = {"Authorization": f"Bearer {other}"}

    response = client.post("/api/v1/skill-hub/report-writer/install", headers=headers)
    assert response.status_code == 201, response.text

    # 两个租户各有一份，目录分开
    assert _skill_dir(artifacts, "default", "report-writer").exists() is False
    assert _skill_dir(artifacts, "tenant-b", "report-writer").is_dir()
    assert client.get("/api/v1/skill-packages").json()["total"] == 0
    assert client.get("/api/v1/skill-packages", headers=headers).json()["total"] == 1


# ---------------------------------------------------------------------------
# 单元层：路径与目录约定
# ---------------------------------------------------------------------------


def test_hub_root_defaults_to_repo_path(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SKILL_HUB_DIR", raising=False)
    expected = Path(__file__).resolve().parents[2] / "hub" / "skills"
    assert skill_package_service.hub_root() == expected


def test_hub_root_reads_environment_variable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("SKILL_HUB_DIR", str(tmp_path / "custom"))
    assert skill_package_service.hub_root() == tmp_path / "custom"


def test_resource_dir_is_tenant_scoped(artifact_dir: Path):
    """资源目录按租户分层：卸载一个租户的技能不会碰到另一个租户。"""
    from app.services.artifacts.service import artifact_root

    relative = skill_package_service._relative_resource_dir("tenant-a", "report-writer")
    assert relative == "skills/tenant-a/report-writer"
    assert (artifact_root() / relative).is_relative_to(artifact_root())
