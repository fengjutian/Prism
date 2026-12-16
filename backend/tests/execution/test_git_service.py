"""git 服务层：状态、差异、提交记录、暂存与提交。

这些用例在临时目录里**建真仓库**（真的 `git init`、真的提交），
不 mock git 命令——mock 掉的东西正好是这里最该被验证的部分
（porcelain v2 的解析、numstat 的解析、路径越界拦截）。

移植自 Octop 的 `src/octop/infra/git/`（MIT License, Copyright (c) Octop contributors）。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.git import (
    GitTarget,
    commit_paths,
    get_diff,
    get_log,
    get_status,
    git_available,
    list_repositories,
    repositories,
    resolve_target,
    stage_paths,
    unstage_paths,
)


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
    """一个带一次初始提交的真仓库。"""
    if not git_available():
        pytest.skip("本机没有装 git")
    root = tmp_path / "demo-repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test User")
    # 别让本机的全局配置影响用例（签名、换行转换）。
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "config", "core.autocrlf", "false")
    (root / "README.md").write_bytes(b"hello\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def branch(repo: Path) -> str:
    return _git(repo, "rev-parse", "--abbrev-ref", "HEAD")


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------


def test_status_reports_branch_and_clean_tree(repo: Path, branch: str):
    status = get_status(GitTarget(repo))

    assert status["is_repo"] is True
    assert status["git_available"] is True
    assert status["branch"] == branch
    assert status["files"] == []
    assert status["added"] == 0
    assert status["removed"] == 0


def test_status_counts_modified_and_untracked_lines(repo: Path):
    (repo / "README.md").write_bytes(b"goodbye\n")
    (repo / "new.txt").write_bytes(b"a\nb\nc\n")

    status = get_status(GitTarget(repo))
    files = status["files"]
    assert isinstance(files, list)
    by_path = {item["path"]: item for item in files}

    assert by_path["README.md"]["status"] == "modified"
    assert by_path["README.md"]["staged"] is False
    assert by_path["README.md"]["added"] == 1
    assert by_path["README.md"]["removed"] == 1

    assert by_path["new.txt"]["status"] == "untracked"
    assert by_path["new.txt"]["added"] == 3

    assert status["added"] == 4
    assert status["removed"] == 1
    assert status["file_count"] == 2


def test_status_of_a_plain_directory_is_not_a_repo(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()

    status = get_status(GitTarget(plain))

    assert status["is_repo"] is False


def test_status_reports_staged_and_unstaged_separately(repo: Path):
    (repo / "README.md").write_bytes(b"hello\nstaged\n")
    _git(repo, "add", "README.md")
    (repo / "README.md").write_bytes(b"hello\nstaged\nunstaged\n")

    status = get_status(GitTarget(repo))
    files = status["files"]
    assert isinstance(files, list)
    entries = [item for item in files if item["path"] == "README.md"]

    assert [item["staged"] for item in entries] == [True, False]


# ---------------------------------------------------------------------------
# 差异
# ---------------------------------------------------------------------------


def test_diff_of_modified_file(repo: Path):
    (repo / "README.md").write_bytes(b"goodbye\n")

    diff = get_diff(GitTarget(repo), "README.md", staged=False)

    assert diff["path"] == "README.md"
    patch = diff["diff"]
    assert isinstance(patch, str)
    assert "+goodbye" in patch
    assert "-hello" in patch
    assert diff["truncated"] is False


def test_diff_of_staged_change(repo: Path):
    (repo / "README.md").write_bytes(b"hello\nstaged\n")
    _git(repo, "add", "README.md")

    staged = get_diff(GitTarget(repo), "README.md", staged=True)
    patch = staged["diff"]
    assert isinstance(patch, str)
    assert "+staged" in patch

    unstaged = get_diff(GitTarget(repo), "README.md", staged=False)
    assert unstaged["diff"] == ""


def test_diff_of_untracked_file_still_shows_content(repo: Path):
    (repo / "new.txt").write_bytes(b"brand new\n")

    diff = get_diff(GitTarget(repo), "new.txt", staged=False)

    patch = diff["diff"]
    assert isinstance(patch, str)
    assert "brand new" in patch


def test_diff_rejects_path_traversal(repo: Path):
    with pytest.raises(AppError) as excinfo:
        get_diff(GitTarget(repo), "../outside.txt", staged=False)

    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR
    assert excinfo.value.status_code == 422


def test_diff_rejects_absolute_path(repo: Path):
    with pytest.raises(AppError) as excinfo:
        get_diff(GitTarget(repo), str(repo / "README.md"), staged=False)

    assert excinfo.value.status_code == 422


def test_diff_of_missing_file_is_not_found(repo: Path):
    with pytest.raises(AppError) as excinfo:
        get_diff(GitTarget(repo), "nope.txt", staged=False)

    assert excinfo.value.code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------------------
# 提交记录
# ---------------------------------------------------------------------------


def test_log_lists_commits(repo: Path):
    commits = get_log(GitTarget(repo), 10)

    assert len(commits) == 1
    assert commits[0]["subject"] == "init"
    assert commits[0]["author"] == "Test User"
    commit_hash, short_hash = commits[0]["hash"], commits[0]["short"]
    assert isinstance(commit_hash, str)
    assert isinstance(short_hash, str)
    assert len(commit_hash) == 40
    assert short_hash == commit_hash[: len(short_hash)]


def test_log_limit_is_bounded(repo: Path):
    assert get_log(GitTarget(repo), 0) == get_log(GitTarget(repo), 1)


# ---------------------------------------------------------------------------
# 暂存与提交
# ---------------------------------------------------------------------------


def test_stage_then_commit(repo: Path, branch: str):
    (repo / "README.md").write_bytes(b"hello\ncommitted\n")

    staged = stage_paths(GitTarget(repo), ["README.md"])
    assert staged == ["README.md"]

    status = get_status(GitTarget(repo))
    files = status["files"]
    assert isinstance(files, list)
    assert any(item["staged"] for item in files)

    result = commit_paths(GitTarget(repo), "更新说明")
    assert result["commit"]

    commits = get_log(GitTarget(repo), 10)
    assert len(commits) == 2
    assert commits[0]["subject"] == "更新说明"


def test_unstage_puts_file_back_to_worktree_only(repo: Path):
    (repo / "README.md").write_bytes(b"hello\nchanged\n")
    stage_paths(GitTarget(repo), ["README.md"])

    unstage_paths(GitTarget(repo), ["README.md"])

    status = get_status(GitTarget(repo))
    files = status["files"]
    assert isinstance(files, list)
    assert not any(item["staged"] for item in files)
    # 内容没丢：改动还在工作区。
    assert (repo / "README.md").read_bytes() == b"hello\nchanged\n"


def test_commit_without_message_is_rejected(repo: Path):
    with pytest.raises(AppError) as excinfo:
        commit_paths(GitTarget(repo), "   ")

    assert excinfo.value.status_code == 422


def test_commit_can_include_unstaged_changes(repo: Path):
    (repo / "README.md").write_bytes(b"hello\nauto\n")

    commit_paths(GitTarget(repo), "自动带上改动", include_unstaged=True)

    commits = get_log(GitTarget(repo), 10)
    assert commits[0]["subject"] == "自动带上改动"


def test_stage_rejects_path_traversal(repo: Path):
    with pytest.raises(AppError) as excinfo:
        stage_paths(GitTarget(repo), ["../evil.txt"])

    assert excinfo.value.status_code == 422


def test_stage_requires_at_least_one_path(repo: Path):
    with pytest.raises(AppError) as excinfo:
        stage_paths(GitTarget(repo), [])

    assert excinfo.value.status_code == 422


# ---------------------------------------------------------------------------
# 允许范围
# ---------------------------------------------------------------------------


def test_git_is_disabled_when_no_root_is_configured(monkeypatch):
    monkeypatch.setattr(settings, "git_repository_roots", "")

    assert repositories.git_enabled() is False
    assert list_repositories() == []
    with pytest.raises(AppError) as excinfo:
        resolve_target("anything")
    assert excinfo.value.status_code == 422


def test_roots_are_parsed_from_a_comma_separated_list(monkeypatch, tmp_path: Path):
    first = tmp_path / "one"
    second = tmp_path / "two"
    first.mkdir()
    second.mkdir()
    monkeypatch.setattr(settings, "git_repository_roots", f"{first}, {second}")

    roots = repositories.allowed_roots()

    assert roots == [first, second]
    assert [item.id for item in list_repositories()] == ["one", "two"]


def test_target_resolves_by_repository_name(monkeypatch, repo: Path):
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))

    target = resolve_target(repo.name)

    assert target.root == repo
    assert target.is_repo() is True


def test_target_resolves_to_the_repo_root_from_a_subdirectory(monkeypatch, repo: Path):
    (repo / "pkg").mkdir()
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))

    target = resolve_target("pkg")

    assert target.root == repo


def test_target_rejects_a_path_outside_the_allowed_roots(monkeypatch, repo: Path, tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))

    with pytest.raises(AppError) as excinfo:
        resolve_target(str(outside))

    assert excinfo.value.status_code == 422


def test_target_rejects_unknown_repository_name(monkeypatch, repo: Path):
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))

    with pytest.raises(AppError) as excinfo:
        resolve_target("no-such-repo")

    assert excinfo.value.code == ErrorCode.NOT_FOUND


def test_target_must_stay_inside_the_given_directory(monkeypatch, repo: Path, tmp_path: Path):
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    assert resolve_target(repo.name, within=repo.parent).root == repo
    with pytest.raises(AppError) as excinfo:
        resolve_target(repo.name, within=elsewhere)
    assert excinfo.value.code == ErrorCode.POLICY_DENIED


def test_target_rejects_repo_root_above_the_given_directory(monkeypatch, repo: Path):
    (repo / "pkg").mkdir()
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))

    # 授权目录只是仓库里的子目录：仓库根在授权目录之外，不能操作。
    with pytest.raises(AppError) as excinfo:
        resolve_target("pkg", within=repo / "pkg")
    assert excinfo.value.code == ErrorCode.POLICY_DENIED
