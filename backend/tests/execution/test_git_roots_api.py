"""仓库目录（平台超管）：列出 `.env` 与界面配置的并集，并能让界面配上。

这些路径是宿主机授权，所以除了功能本身，还要把两道闸门钉住：
非平台超管一律 403；`.env` 写的条目在界面里删不掉。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.git import git_available
from app.services.git.roots_store import roots_file
from app.services.identity.api_keys import ApiKeyService


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
        errors="replace",
    )


@pytest.fixture(autouse=True)
def fresh_roots_file():
    """界面配置落在 artifact_dir 里，不在业务表里，得自己清。"""
    path = roots_file()
    path.unlink(missing_ok=True)
    yield
    path.unlink(missing_ok=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    if not git_available():
        pytest.skip("本机没有装 git")
    root = tmp_path / "ui-repo"
    root.mkdir()
    _git(root, "init", "-q")
    return root


@pytest.fixture
def no_env_roots(monkeypatch):
    """把 `.env` 那一层清空，只看界面配置。"""
    monkeypatch.setattr(settings, "git_repository_roots", "")


@pytest.fixture
def platform_key(client, admin_auth):
    """造一把平台超管密钥（这个标记没有 API 能授予，只能直接改库）。"""
    with SessionLocal() as db:
        record, raw = ApiKeyService(db).create(name=f"roots-{uuid4().hex[:8]}", role="admin")
        record.is_platform_admin = True
        db.commit()
    return raw


def _use(client, raw: str) -> None:
    client.headers["Authorization"] = f"Bearer {raw}"


def test_plain_admin_cannot_read_or_write(client, monkeypatch):
    """普通 admin 也不行：这是平台超管的授权面。"""
    monkeypatch.setattr(settings, "git_repository_roots", "")

    assert client.get("/api/v1/git/roots").status_code == 403
    assert client.put("/api/v1/git/roots", json={"paths": []}).status_code == 403


def test_add_and_remove_a_directory(client, repo: Path, platform_key: str, no_env_roots):
    _use(client, platform_key)

    created = client.put("/api/v1/git/roots", json={"paths": [str(repo)]})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["enabled"] is True
    assert body["total"] == 1
    assert body["roots"][0]["path"] == str(repo)
    assert body["roots"][0]["source"] == "ui"
    assert body["roots"][0]["is_repo"] is True

    # 立刻生效：仓库列表里能看到，不用重启
    listed = client.get("/api/v1/git/repositories")
    assert listed.status_code == 200, listed.text
    assert [item["name"] for item in listed.json()["repositories"]] == [repo.name]

    removed = client.put("/api/v1/git/roots", json={"paths": []})
    assert removed.status_code == 200
    assert removed.json()["total"] == 0
    assert removed.json()["enabled"] is False
    # 关了之后接口回到 422（功能关闭，不是资源不存在）
    assert client.get("/api/v1/git/repositories").status_code == 422


def test_env_roots_survive_ui_edits(client, repo: Path, tmp_path: Path, platform_key: str, monkeypatch):
    """`.env` 是运维底线：界面只能追加，整表替换也删不掉它。"""
    env_repo = tmp_path / "env-repo"
    env_repo.mkdir()
    monkeypatch.setattr(settings, "git_repository_roots", str(env_repo))

    _use(client, platform_key)
    body = client.put("/api/v1/git/roots", json={"paths": [str(repo)]}).json()

    sources = {item["path"]: item["source"] for item in body["roots"]}
    assert sources[str(env_repo)] == "env"
    assert sources[str(repo)] == "ui"

    # 再整表替换成空：只剩 .env 那一条
    body = client.put("/api/v1/git/roots", json={"paths": []}).json()
    assert [item["path"] for item in body["roots"]] == [str(env_repo)]
    assert body["enabled"] is True


def test_rejects_relative_and_missing_paths(client, tmp_path: Path, platform_key: str, no_env_roots):
    _use(client, platform_key)

    relative = client.put("/api/v1/git/roots", json={"paths": ["relative/dir"]})
    assert relative.status_code == 422, relative.text
    assert "绝对路径" in relative.json()["error"]["message"]

    missing = client.put("/api/v1/git/roots", json={"paths": [str(tmp_path / "nope")]})
    assert missing.status_code == 422, missing.text
    assert "不存在" in missing.json()["error"]["message"]

    # 失败不落盘：文件里仍然是空的
    assert not roots_file().exists()
