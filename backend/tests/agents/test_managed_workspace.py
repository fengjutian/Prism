import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.tooling.workspace import managed


@pytest.mark.parametrize("database", [False, True])
def test_managed_workspace(tmp_path, monkeypatch, database):
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path))
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "workspace_database_url", f"sqlite:///{tmp_path}/files.db" if database else "")
    first = managed.ManagedWorkspace("first")
    second = managed.ManagedWorkspace("second")
    assert first.write("src/a.txt", "测试") == 6
    assert first.paths() == ["src/a.txt"]
    assert first.read("src/a.txt").decode() == "测试"
    assert second.paths() == []
    first.write("src/a.txt", "new")
    assert first.read("src/a.txt") == b"new"
    for path in ["../a", "/a", "C:/a", "src/../a", "a\\b", "con.txt", "file:a", "a./b"]:
        with pytest.raises(AppError):
            first.write(path, "no")
    with pytest.raises(AppError):
        first.write("a", "x" * (managed.LIMIT + 1))
    monkeypatch.setattr(settings, "executor_enabled", False)
    with pytest.raises(AppError):
        asyncio.run(managed.managed_action("first", managed.RUN, {}))


def test_stale_revision(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path))
    monkeypatch.setattr(settings, "storage_backend", "local")
    monkeypatch.setattr(settings, "workspace_database_url", "")
    path = {"path": "notes.txt"}
    initial = asyncio.run(
        managed.managed_action("shared", managed.WRITE, {**path, "text": "start", "expected_sha256": "missing"})
    )
    read = asyncio.run(managed.managed_action("shared", managed.READ, path))
    assert read["sha256"] == initial["sha256"]
    expected = {**path, "expected_sha256": read["sha256"]}
    asyncio.run(managed.managed_action("shared", managed.EDIT, {**expected, "old": "start", "new": "first"}))
    with pytest.raises(AppError) as exc:
        asyncio.run(managed.managed_action("shared", managed.WRITE, {**expected, "text": "second"}))
    assert exc.value.status_code == 409
    assert managed.ManagedWorkspace("shared").read("notes.txt") == b"first"


def test_managed_sandbox(tmp_path, monkeypatch):
    from app.services.tooling.workspace import actions

    monkeypatch.setattr(settings, "workspace_database_url", "")
    monkeypatch.setattr(settings, "workspace_storage_backend", "local")
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path))
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    store = managed.ManagedWorkspace("sandbox")
    store.write("package.json", '{"scripts":{"test":"node index.js"}}')
    store.write("index.js", "test")
    store.write("private.txt", "exclude")

    async def run(self, **kwargs):
        assert kwargs["require_offline"]
        project = kwargs["workspace_dir"] / "project"
        assert sorted(p.name for p in project.iterdir()) == ["index.js", "package.json"]
        assert kwargs["command"] == "cd /workspace/project && npm run test"
        return SimpleNamespace(status="succeeded", stdout="ok", stderr="", exit_code=0)

    monkeypatch.setattr(actions.ExecutorClient, "run", run)
    args = {"files": ["package.json", "index.js"], "script": "test"}
    assert asyncio.run(managed.managed_action("sandbox", managed.RUN, args))["exit_code"] == 0
