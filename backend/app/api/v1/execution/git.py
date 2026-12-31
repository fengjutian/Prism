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

from app.api.contracts import ResponsesSpec
from app.api.deps import get_principal, principal_actor, require_permission, require_platform_admin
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
    GitRootEntryRead,
    GitRootsRead,
    GitRootsUpdateRequest,
    GitStagedRead,
    GitStatusRead,
)
from app.services.audit.service import AuditService
from app.services.git import (
    commit_paths,
    get_diff,
    get_log,
    get_status,
    git_enabled,
    list_repositories,
    resolve_target,
    root_entries,
    save_roots,
    stage_paths,
    unstage_paths,
)
from app.services.git.inspect_refs import inspect
from app.services.skills_catalog.builtin_skills import ensure_builtin_skills
from app.services.tooling.builtin.git import ensure_git_tools

_ERRORS: ResponsesSpec = {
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


@router.get("/git/roots", response_model=GitRootsRead, responses=_ERRORS)
def read_git_roots(
    _principal: Principal = Depends(require_platform_admin),
):
    """允许的仓库目录清单。

    只给**平台超管**：这些是宿主机上的绝对路径，看到它们等于看到机器上
    有哪些代码仓库；普通成员只需要仓库名，不需要知道它落在哪。
    """
    entries = root_entries()
    return GitRootsRead(
        roots=[GitRootEntryRead(**entry) for entry in entries],
        total=len(entries),
        enabled=git_enabled(),
    )


@router.put("/git/roots", response_model=GitRootsRead, responses=_ERRORS)
def update_git_roots(
    payload: GitRootsUpdateRequest,
    principal: Principal = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    """整表替换**界面配置**的仓库目录。`.env` 里的条目不受影响。

    这是宿主机层面的授权：谁能往这里加一条路径，谁就能让平台读写那个目录，
    所以只开给平台超管，并写审计。保存后立刻生效（读点每次都读文件），
    同时把 `git.*` 工具与 `git` 内置技能补播种到当前租户——否则「配好了却没有工具」
    比「没配」更让人困惑。
    """
    before = [entry["path"] for entry in root_entries() if entry["source"] == "ui"]
    roots = save_roots(payload.paths)
    created_tools = ensure_git_tools(db)
    created_skills = ensure_builtin_skills(db)
    AuditService(db).record(
        action="git.roots.updated",
        actor=principal_actor(principal),
        resource="git:roots",
        decision="allow",
        reason="更新允许操作的仓库目录",
        detail={
            "before": before,
            "after": [str(item) for item in roots],
            "created_tools": created_tools,
            "created_skills": created_skills,
        },
    )
    db.commit()

    entries = root_entries()
    return GitRootsRead(
        roots=[GitRootEntryRead(**entry) for entry in entries],
        total=len(entries),
        enabled=git_enabled(),
    )


@router.get("/git/performance-audit", responses=_ERRORS)
def git_performance_audit(
    repo: str = Query(min_length=1, max_length=1024),
    revision: str = Query("HEAD", pattern=r"^(HEAD|[0-9a-fA-F]{7,64})$"),
    _principal: Principal = Depends(require_permission(READ)),
) -> dict:
    """只读分析授权仓库中的指定提交，不运行仓库代码。"""
    _require_enabled()
    return inspect(resolve_target(repo), "git.performance_audit", {"revision": revision})


@router.get("/git/status", response_model=GitStatusRead, responses=_ERRORS)
def read_git_status(
    repo: str = Query(min_length=1, max_length=512),
    _principal: Principal = Depends(require_permission(READ)),
):
    """仓库状态：分支、领先/落后、文件改动与增删行数。"""
    _require_enabled()
    target = resolve_target(repo)
    snapshot = get_status(target)
    return GitStatusRead.model_validate({**snapshot, "repo": str(target.root)})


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
    return GitDiffRead.model_validate({**diff, "repo": str(target.root)})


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
    return GitLogRead.model_validate({"repo": str(target.root), "commits": commits, "total": len(commits)})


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
