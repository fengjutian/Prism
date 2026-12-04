"""git 接口：仓库列表、状态、差异、提交记录，以及 stage / unstage / commit。

移植自 Octop 的 git 能力（MIT License, Copyright (c) Octop contributors）。

## 范围

只有运维在 `git_repository_roots` 里划定的仓库能被操作；**留空 = 不开放**，
这些接口一律返回 422（而不是 404——功能是关着的，不是资源不存在）。

写操作（stage / unstage / commit）要 `invoke:tools` 权限：
它们会真的改动别人的仓库，权限档位和「调用工具」一致。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_principal, require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import INVOKE_TOOLS, READ, Principal
from app.db.session import get_db
from app.schemas.dto import ErrorEnvelope
from app.schemas.git_dto import (
    GitCommitRequest,
    GitCommittedRead,
    GitDiffRead,
    GitLogRead,
    GitPathsRequest,
    GitRepositoryListRead,
    GitRepositoryRead,
    GitStagedRead,
    GitStatusRead,
)
from app.services.git import (
    commit_paths,
    get_diff,
    get_log,
    get_status,
    git_enabled,
    list_repositories,
    resolve_target,
    stage_paths,
    unstage_paths,
)

_ERRORS = {
    401: {"model": ErrorEnvelope, "description": "未认证"},
    403: {"model": ErrorEnvelope, "description": "无权限"},
    404: {"model": ErrorEnvelope, "description": "资源不存在"},
    422: {"model": ErrorEnvelope, "description": "参数非法或仓库不在允许范围内"},
}

router = APIRouter(prefix="/api/v1", tags=["git"], dependencies=[Depends(get_principal)])


def _require_enabled() -> None:
    """没划定仓库范围时，git 能力是关闭的。"""
    if not git_enabled():
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "平台没有开放 git 能力（未配置 git_repository_roots）",
            status_code=422,
        )


@router.get("/git/repositories", response_model=GitRepositoryListRead, responses=_ERRORS)
def list_git_repositories(
    _principal: Principal = Depends(require_permission(READ)),
):
    """列出允许操作的仓库。"""
    _require_enabled()
    repositories = list_repositories()
    return GitRepositoryListRead(
        repositories=[
            GitRepositoryRead(
                id=item.id,
                name=item.name,
                path=str(item.path),
                is_repo=item.is_repo,
            )
            for item in repositories
        ],
        total=len(repositories),
    )


@router.get("/git/status", response_model=GitStatusRead, responses=_ERRORS)
def read_git_status(
    repo: str = Query(min_length=1, max_length=512),
    _principal: Principal = Depends(require_permission(READ)),
):
    """仓库状态：分支、领先/落后、文件改动与增删行数。"""
    _require_enabled()
    target = resolve_target(repo)
    snapshot = get_status(target)
    return GitStatusRead(repo=str(target.root), **snapshot)


@router.get("/git/diff", response_model=GitDiffRead, responses=_ERRORS)
def read_git_diff(
    repo: str = Query(min_length=1, max_length=512),
    path: str = Query(min_length=1, max_length=1024),
    staged: bool = Query(default=False),
    _principal: Principal = Depends(require_permission(READ)),
):
    """单个文件的差异。`staged=true` 看已暂存的改动。"""
    _require_enabled()
    target = resolve_target(repo)
    diff = get_diff(target, path, staged=staged)
    return GitDiffRead(repo=str(target.root), **diff)


@router.get("/git/log", response_model=GitLogRead, responses=_ERRORS)
def read_git_log(
    repo: str = Query(min_length=1, max_length=512),
    limit: int = Query(default=20, ge=1, le=200),
    _principal: Principal = Depends(require_permission(READ)),
):
    """最近的提交记录。"""
    _require_enabled()
    target = resolve_target(repo)
    commits = get_log(target, limit)
    return GitLogRead(repo=str(target.root), commits=commits, total=len(commits))


@router.post("/git/stage", response_model=GitStagedRead, responses=_ERRORS)
def stage_git_paths(
    payload: GitPathsRequest,
    _principal: Principal = Depends(require_permission(INVOKE_TOOLS)),
    _db: Session = Depends(get_db),
):
    """把文件加入暂存区（不提交）。"""
    _require_enabled()
    target = resolve_target(payload.repo)
    staged = stage_paths(target, payload.paths)
    return GitStagedRead(repo=str(target.root), paths=staged)


@router.post("/git/unstage", response_model=GitStagedRead, responses=_ERRORS)
def unstage_git_paths(
    payload: GitPathsRequest,
    _principal: Principal = Depends(require_permission(INVOKE_TOOLS)),
    _db: Session = Depends(get_db),
):
    """把文件移出暂存区（文件内容不变）。"""
    _require_enabled()
    target = resolve_target(payload.repo)
    unstaged = unstage_paths(target, payload.paths)
    return GitStagedRead(repo=str(target.root), paths=unstaged)


@router.post("/git/commit", response_model=GitCommittedRead, responses=_ERRORS)
def commit_git_paths(
    payload: GitCommitRequest,
    _principal: Principal = Depends(require_permission(INVOKE_TOOLS)),
    _db: Session = Depends(get_db),
):
    """提交暂存区里的内容。"""
    _require_enabled()
    target = resolve_target(payload.repo)
    result = commit_paths(
        target,
        payload.message,
        include_unstaged=payload.include_unstaged,
    )
    return GitCommittedRead(repo=str(target.root), commit=str(result["commit"]))
