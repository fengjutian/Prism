"""git 能力的**允许范围**：哪些仓库允许被操作，以及怎么把它们解析成目标。

移植自 Octop 的仓库目标概念（MIT License, Copyright (c) Octop contributors），
但**范围划定是我们自己加的**：Octop 的工作区是「当前会话绑定的那一个目录」，
我们是多租户平台——仓库路径由用户给，而 git 的写操作（stage / commit）
会真的改动**别人的仓库**，所以必须由运维先划定范围。

## 范围从哪来

`git_repository_roots` 配置项，逗号分隔的**绝对路径**。留空 = **不开放 git 能力**：
既不注册 git 工具，也不暴露任何 git 接口。

界面上还能再配一份（`roots_store.py`，只有平台超管能改），两者取并集：
`.env` 是运维底线，界面条目只能追加。范围之外的路径一律拒绝——包括
「看起来在里面」的软链接越界。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.git.roots_store import stored_roots
from app.services.git.target import GitTarget


@dataclass(frozen=True)
class GitRepository:
    """一个允许操作的仓库根。"""

    id: str
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def is_repo(self) -> bool:
        """这个根目录本身是不是 git 仓库（是的话它就是可操作的对象）。"""
        return GitTarget(self.path).is_repo()

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "path": str(self.path),
            "is_repo": self.is_repo,
        }


def env_roots() -> list[Path]:
    """运维写在 `.env`（或进程环境变量）里的仓库根。"""
    raw = str(getattr(settings, "git_repository_roots", "") or "").strip()
    if not raw:
        return []
    roots: list[Path] = []
    for piece in raw.split(","):
        text = piece.strip()
        if not text:
            continue
        path = Path(os.path.normpath(Path(text).expanduser()))
        if not path.is_absolute():
            # 相对路径没有意义（相对谁？进程工作目录还是配置文件目录？），直接忽略。
            continue
        if path not in roots:
            roots.append(path)
    return roots


def allowed_roots() -> list[Path]:
    """允许操作的仓库根 = 运维配置 ∪ 界面配置。

    `.env` 始终生效，界面加的只能追加、删不掉它——运维的底线不能被租户改掉。
    """
    roots = env_roots()
    for path in stored_roots():
        if path not in roots:
            roots.append(path)
    return roots


def root_entries() -> list[dict[str, Any]]:
    """给管理界面看的完整清单：每条带上来源（env / ui）与是否真是仓库。"""
    entries: list[dict[str, Any]] = []
    env = {str(path) for path in env_roots()}
    for path in allowed_roots():
        repository = GitRepository(id=path.name or str(path), path=path)
        entries.append(
            {
                "id": repository.id,
                "name": repository.name,
                "path": str(path),
                "is_repo": repository.is_repo,
                "source": "env" if str(path) in env else "ui",
            }
        )
    return entries


def git_enabled() -> bool:
    """有没有划定 git 范围。留空 = 不开放。"""
    return bool(allowed_roots())


def list_repositories() -> list[GitRepository]:
    """列出允许操作的仓库根。

    目录名相同的根会拿到不同的 id（后一个加序号），避免「按名字选仓库」时指错。
    """
    repositories: list[GitRepository] = []
    used: dict[str, int] = {}
    for root in allowed_roots():
        name = root.name or str(root)
        count = used.get(name, 0) + 1
        used[name] = count
        repo_id = name if count == 1 else f"{name}#{count}"
        repositories.append(GitRepository(id=repo_id, path=root))
    return repositories


def _inside(candidate: Path, root: Path) -> bool:
    """candidate 是否落在 root 之内（两边都解析过软链接）。"""
    try:
        candidate.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _resolve_candidate(spec: str) -> Path:
    """把用户给的仓库标识解析成一个绝对路径候选。"""
    roots = allowed_roots()
    if not roots:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "平台没有开放 git 能力（未配置 git_repository_roots）",
            status_code=422,
        )
    text = str(spec or "").strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "没有指定仓库", status_code=422)

    raw = Path(text).expanduser()
    if raw.is_absolute():
        candidate = Path(os.path.normpath(raw))
        if not any(_inside(candidate, root) for root in roots):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "该路径不在允许的仓库范围内",
                status_code=422,
                details={"path": text},
            )
        return candidate

    # 先按目录名精确匹配（列表里展示的就是这个 id）。
    for root in roots:
        if root.name == text:
            return root
    # 再按「根目录下的相对路径」试。
    for root in roots:
        candidate = Path(os.path.normpath(root / text))
        if candidate.exists():
            return candidate
    raise AppError(
        ErrorCode.NOT_FOUND,
        f"没有找到名为 {text} 的仓库",
        status_code=404,
        details={"repo": text},
    )


def resolve_target(spec: str, *, within: Path | None = None) -> GitTarget:
    """把仓库标识解析成 git 操作目标。

    标识可以是：配置的根目录名、根目录下的相对路径、或范围内的绝对路径。
    指向的是仓库内的**子目录**时，会向上找到真正的仓库根——
    否则 git 报出来的路径口径和统计口径就跟着子目录走了。

    `within` 非空时额外要求候选路径和最终仓库根都落在该目录内（解析软链接后），
    供开启了目录隔离的 Agent 使用：全局仓库范围之外，再收紧到它的授权目录。
    """
    roots = allowed_roots()
    candidate = _resolve_candidate(spec)
    if within is not None and not _inside(candidate, within):
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "该仓库不在 Agent 的授权目录内",
            status_code=403,
            details={"repo": spec},
        )
    for root in roots:
        if not _inside(candidate, root):
            continue
        # 从候选目录向上找带 .git 的祖先，但不许越过配置好的根。
        current = candidate
        while True:
            if GitTarget(current).is_repo():
                if within is not None and not _inside(current, within):
                    # 授权目录只是仓库里的子目录：操作仓库会触达授权目录之外的文件。
                    raise AppError(
                        ErrorCode.POLICY_DENIED,
                        "该仓库不在 Agent 的授权目录内",
                        status_code=403,
                        details={"repo": spec},
                    )
                return GitTarget(current)
            if current == root or current.parent == current:
                break
            current = current.parent
        # 没找到仓库根：把候选本身当目标，由调用方报「不是 git 仓库」。
        return GitTarget(candidate)
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        "该路径不在允许的仓库范围内",
        status_code=422,
        details={"repo": spec},
    )


__all__ = [
    "GitRepository",
    "allowed_roots",
    "env_roots",
    "git_enabled",
    "list_repositories",
    "resolve_target",
    "root_entries",
]
