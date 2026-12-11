"""git 接口：仓库列表、状态、差异、提交记录、stage / unstage / commit。

外加一条**回归用例**：内置工具（`skill.*` / `git.*`）必须在工具网关里有执行分支。
它们注册成 `execution_type="builtin"`，但内建白名单里并没有它们——
网关里没有分支的话，工具一旦被放行就只会 500（"没有可用的内置实现"）。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.git import git_available
from app.services.tooling.builtin import git as git_tools
from app.services.tooling.builtin import skills as skill_tools


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    if not git_available():
        pytest.skip("本机没有装 git")
    root = tmp_path / "demo-repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test User")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "config", "core.autocrlf", "false")
    (root / "README.md").write_bytes(b"hello\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def allowed_repo(monkeypatch, repo: Path) -> Path:
    """把仓库划进允许范围。"""
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))
    return repo


# ---------------------------------------------------------------------------
# 关闭状态
# ---------------------------------------------------------------------------


def test_endpoints_are_closed_when_no_root_is_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "git_repository_roots", "")

    response = client.get("/api/v1/git/repositories")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


# ---------------------------------------------------------------------------
# 读
# ---------------------------------------------------------------------------


def test_list_repositories(client, allowed_repo: Path):
    response = client.get("/api/v1/git/repositories")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["repositories"][0]["name"] == allowed_repo.name
    assert body["repositories"][0]["is_repo"] is True


def test_read_status(client, allowed_repo: Path):
    (allowed_repo / "README.md").write_bytes(b"hello\nworld\n")

    response = client.get("/api/v1/git/status", params={"repo": allowed_repo.name})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_repo"] is True
    assert body["file_count"] == 1
    assert body["files"][0]["path"] == "README.md"
    assert body["added"] == 1


def test_read_diff(client, allowed_repo: Path):
    (allowed_repo / "README.md").write_bytes(b"hello\nworld\n")

    response = client.get(
        "/api/v1/git/diff",
        params={"repo": allowed_repo.name, "path": "README.md"},
    )

    assert response.status_code == 200, response.text
    assert "+world" in response.json()["diff"]


def test_diff_rejects_path_traversal(client, allowed_repo: Path):
    response = client.get(
        "/api/v1/git/diff",
        params={"repo": allowed_repo.name, "path": "../outside.txt"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_read_log(client, allowed_repo: Path):
    response = client.get("/api/v1/git/log", params={"repo": allowed_repo.name})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["commits"][0]["subject"] == "init"


# ---------------------------------------------------------------------------
# 写
# ---------------------------------------------------------------------------


def test_stage_and_commit(client, allowed_repo: Path):
    (allowed_repo / "README.md").write_bytes(b"hello\nchanged\n")

    staged = client.post(
        "/api/v1/git/stage",
        json={"repo": allowed_repo.name, "paths": ["README.md"]},
    )
    assert staged.status_code == 200, staged.text
    assert staged.json()["paths"] == ["README.md"]

    committed = client.post(
        "/api/v1/git/commit",
        json={"repo": allowed_repo.name, "message": "改一下说明"},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["commit"]

    log = client.get("/api/v1/git/log", params={"repo": allowed_repo.name}).json()
    assert log["commits"][0]["subject"] == "改一下说明"


def test_viewer_cannot_write(client, make_key, allowed_repo: Path):
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"

    response = client.post(
        "/api/v1/git/stage",
        json={"repo": allowed_repo.name, "paths": ["README.md"]},
    )

    assert response.status_code == 403


# ---------------------------------------------------------------------------
# 工具网关的执行分支
# ---------------------------------------------------------------------------


def _allow(client, agent_id: str, tool_name: str) -> None:
    response = client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent_id,
            "tool_name": tool_name,
            "effect": "allow",
            "priority": 100,
            "note": "测试放行",
        },
    )
    assert response.status_code == 201, response.text


def test_skill_list_tool_is_dispatched_by_the_gateway(client, agent):
    """回归：`skill.*` 注册成 builtin，但网关里必须有执行分支。"""
    with SessionLocal() as db:
        skill_tools.ensure_skill_tools(db)
        db.commit()
    _allow(client, agent["id"], skill_tools.SKILL_LIST_TOOL)

    response = client.post(
        f"/api/v1/agents/{agent['id']}/tools/{skill_tools.SKILL_LIST_TOOL}/invoke",
        json={"arguments": {}},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded", body
    assert "skills" in body["result"]


def test_git_status_tool_is_dispatched_by_the_gateway(client, agent, allowed_repo: Path):
    with SessionLocal() as db:
        git_tools.ensure_git_tools(db)
        db.commit()
    _allow(client, agent["id"], git_tools.GIT_STATUS_TOOL)

    response = client.post(
        f"/api/v1/agents/{agent['id']}/tools/{git_tools.GIT_STATUS_TOOL}/invoke",
        json={"arguments": {"repo": allowed_repo.name}},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded", body
    assert body["result"]["is_repo"] is True


def test_git_tools_are_not_registered_when_git_is_disabled(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "git_repository_roots", "")

    with SessionLocal() as db:
        created = git_tools.ensure_git_tools(db)
        db.commit()

    assert created == []
