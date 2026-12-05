"""git 能力：仓库范围划定 + 本机 git 操作。

移植自 Octop 的 `src/octop/infra/git/`（MIT License, Copyright (c) Octop contributors）。

三个模块各管一段：

- `target.py` —— 一个仓库根目录，以及**路径越界校验**（所有对外入口都先过它）；
- `repositories.py` —— 允许操作的仓库范围（`git_repository_roots` 配置）与标识解析；
- `repo.py` —— 真正跑 `git` 命令的那一层（status / diff / log / stage / commit）。

上游的 `binary.py`（Docker 沙箱执行目标）与 `message.py`（提交信息模板）
**没有搬**：前者要求平台有沙箱执行器，后者是纯文案。
"""

from app.services.git.repo import (
    GitCommit,
    GitFileChange,
    GitStatusSnapshot,
    commit_paths,
    ensure_repo,
    get_diff,
    get_log,
    get_status,
    git_available,
    stage_paths,
    unstage_paths,
)
from app.services.git.repositories import (
    GitRepository,
    allowed_roots,
    env_roots,
    git_enabled,
    list_repositories,
    resolve_target,
    root_entries,
)
from app.services.git.roots_store import roots_file, save_roots, stored_roots, validate_root
from app.services.git.target import GitTarget, is_git_repo

__all__ = [
    "GitCommit",
    "GitFileChange",
    "GitRepository",
    "GitStatusSnapshot",
    "GitTarget",
    "allowed_roots",
    "commit_paths",
    "ensure_repo",
    "env_roots",
    "get_diff",
    "get_log",
    "get_status",
    "git_available",
    "git_enabled",
    "is_git_repo",
    "list_repositories",
    "resolve_target",
    "root_entries",
    "roots_file",
    "save_roots",
    "stage_paths",
    "stored_roots",
    "unstage_paths",
    "validate_root",
]
