"""Git 查询与操作（在本机进程里跑 `git` 命令）。

移植自 Octop 的 `src/octop/infra/git/repo.py`
（MIT License, Copyright (c) Octop contributors）。

## 与上游的差异

1. **同步**。上游跑在沙箱执行器里（async），我们直接在本机跑 `subprocess`，
   所以是同步函数；调用方（路由、工具）自己决定要不要丢线程池。
2. **错误类型**换成我们的 `AppError`：
   - 参数非法 / 路径越界 → 422 `VALIDATION_ERROR`；
   - 仓库或文件不存在 → 404 `NOT_FOUND`；
   - 服务器没装 git → 501 `INTERNAL_ERROR`。
3. **只做本机目录**。上游还有 Docker 沙箱目标（`binary.py`），我们不搬——
   沙箱执行由集成方另行接线，别往这个模块里塞 docker 分支。

## 读操作与写操作的差别

读操作（status / diff / log）额外带 `--no-optional-locks -c core.fsmonitor=`：
仓库自己的配置里可以挂 `core.fsmonitor` 钩子（那是个可执行程序），
关掉它就免得**我们后台的查询**顺手把仓库配置里的钩子跑起来。
写操作是用户明确发起的，不加这层限制。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field

from app.core.errors import AppError, ErrorCode
from app.services.git.target import GitTarget

_READ_ONLY_ARGS = ["--no-optional-locks", "-c", "core.fsmonitor="]
_STATUS_TIMEOUT_S = 60.0
_DIFF_TIMEOUT_S = 30.0
_LOG_TIMEOUT_S = 30.0
_WRITE_TIMEOUT_S = 60.0
_STATUS_MAX_BYTES = 8 * 1024 * 1024
_DIFF_MAX_BYTES = 2 * 1024 * 1024
_LOG_MAX_BYTES = 1024 * 1024
_SMALL_MAX_BYTES = 64 * 1024
_UNTRACKED_SAMPLE_BYTES = 1024 * 1024
_LOG_MAX_LIMIT = 200

_STATUS_NAMES = {
    "M": "modified",
    "A": "added",
    "D": "deleted",
    "R": "renamed",
    "C": "copied",
    "T": "typechange",
}


@dataclass(frozen=True)
class GitFileChange:
    """一个文件的状态。"""

    path: str
    status: str
    staged: bool
    added: int | None = None
    removed: int | None = None
    orig_path: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "status": self.status,
            "staged": self.staged,
            "added": self.added,
            "removed": self.removed,
            "orig_path": self.orig_path,
        }


@dataclass(frozen=True)
class GitCommit:
    """一条提交记录。"""

    sha: str
    short: str
    author: str
    date: str
    subject: str

    def to_dict(self) -> dict[str, object]:
        return {
            "hash": self.sha,
            "short": self.short,
            "author": self.author,
            "date": self.date,
            "subject": self.subject,
        }


@dataclass
class GitStatusSnapshot:
    """仓库状态快照。"""

    is_repo: bool
    git_available: bool
    branch: str | None = None
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    head_short: str | None = None
    files: list[GitFileChange] = field(default_factory=list)
    added: int = 0
    removed: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "is_repo": self.is_repo,
            "git_available": self.git_available,
            "branch": self.branch,
            "upstream": self.upstream,
            "ahead": self.ahead,
            "behind": self.behind,
            "head": self.head_short,
            "files": [item.to_dict() for item in self.files],
            "file_count": len(self.files),
            "added": self.added,
            "removed": self.removed,
        }


@dataclass
class _PorcelainEntry:
    path: str
    xy: str = ""
    orig: str | None = None
    unmerged: bool = False
    untracked: bool = False


@dataclass
class _PorcelainInfo:
    branch: str | None = None
    head_short: str | None = None
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    entries: list[_PorcelainEntry] = field(default_factory=list)


def git_available() -> bool:
    """本机有没有装 git。"""
    return shutil.which("git") is not None


def _not_a_repo(target: GitTarget) -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        f"{target.root} 不是 git 仓库",
        status_code=422,
        details={"path": str(target.root)},
    )


def ensure_repo(target: GitTarget) -> None:
    """目标必须是一个存在的 git 仓库根，否则报错。"""
    if not target.exists():
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"仓库目录不存在：{target.root}",
            status_code=404,
            details={"path": str(target.root)},
        )
    if not target.is_repo():
        raise _not_a_repo(target)


def _run_git(
    target: GitTarget,
    args: list[str],
    *,
    timeout: float,
    max_bytes: int,
    read_query: bool = False,
    check: bool = True,
    stdin: bytes | None = None,
) -> tuple[int, bytes, bytes]:
    """跑一条 git 命令，返回 (退出码, stdout, stderr)。

    读操作会带上 `--no-optional-locks -c core.fsmonitor=`，见模块文档。
    """
    if not git_available():
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "服务器上没有安装 git，无法执行仓库操作",
            status_code=501,
        )
    full = [*_READ_ONLY_ARGS, *args] if read_query else [*args]
    try:
        proc = subprocess.run(
            ["git", *full],
            cwd=str(target.root),
            input=stdin,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"git {args[0]} 超时（{timeout:.0f}s）",
            status_code=504,
        ) from None
    except OSError as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "无法执行 git 命令",
            status_code=501,
        ) from exc
    if check and proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            detail[:400] or f"git {args[0]} 执行失败",
            status_code=422,
        )
    return proc.returncode, proc.stdout[:max_bytes], proc.stderr[:max_bytes]


def _parse_status_porcelain(stdout: bytes) -> _PorcelainInfo:
    """解析 `git status --porcelain=v2 --branch -z` 的输出。"""
    tokens = stdout.decode("utf-8", "surrogateescape").split("\0")
    info = _PorcelainInfo()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token:
            continue
        if token.startswith("# branch.head "):
            value = token[len("# branch.head ") :]
            info.branch = None if value == "(detached)" else value
        elif token.startswith("# branch.oid "):
            info.head_short = token[len("# branch.oid ") :][:8] or None
        elif token.startswith("# branch.upstream "):
            info.upstream = token[len("# branch.upstream ") :]
        elif token.startswith("# branch.ab "):
            for piece in token[len("# branch.ab ") :].split():
                if piece.startswith("+"):
                    info.ahead = int(piece[1:] or 0)
                elif piece.startswith("-"):
                    info.behind = int(piece[1:] or 0)
        elif token.startswith("? "):
            info.entries.append(_PorcelainEntry(path=token[2:], untracked=True))
        elif token.startswith("! "):
            continue
        elif token.startswith("1 "):
            fields = token.split(" ", 8)
            if len(fields) >= 9:
                info.entries.append(_PorcelainEntry(xy=fields[1], path=fields[8]))
        elif token.startswith("2 "):
            fields = token.split(" ", 9)
            if len(fields) >= 10:
                orig = tokens[i] if i < len(tokens) else None
                i += 1
                info.entries.append(_PorcelainEntry(xy=fields[1], path=fields[9], orig=orig))
        elif token.startswith("u "):
            fields = token.split(" ", 10)
            if len(fields) >= 11:
                info.entries.append(_PorcelainEntry(xy=fields[1], path=fields[10], unmerged=True))
    return info


def _parse_numstat(stdout: bytes) -> dict[str, tuple[int | None, int | None]]:
    """解析 `git diff --numstat -z` 的输出（重命名时路径分两段）。"""
    tokens = stdout.decode("utf-8", "surrogateescape").split("\0")
    stats: dict[str, tuple[int | None, int | None]] = {}
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token:
            continue
        parts = token.split("\t")
        added = int(parts[0]) if parts and parts[0].isdigit() else None
        removed = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        if len(parts) >= 3 and parts[2]:
            stats[parts[2]] = (added, removed)
            continue
        # 重命名：token 里路径为空，后面跟两个路径（旧、新）。
        if i + 2 <= len(tokens):
            i += 2
            new_path = tokens[i - 1]
            if new_path:
                stats[new_path] = (added, removed)
    return stats


def _untracked_added_lines(target: GitTarget, rel: str) -> int | None:
    """未跟踪文件的行数（读不出来就返回 None，不猜）。"""
    text = target.read_text(rel)
    if text is None:
        return None
    sample = text[:_UNTRACKED_SAMPLE_BYTES]
    if "\x00" in sample[:8192]:
        return None
    return len(sample.splitlines())


def get_status(target: GitTarget) -> dict[str, object]:
    """仓库状态：分支、领先/落后、文件列表与增删行数。

    目标不是仓库时返回 `{"is_repo": False, ...}`，**不抛错**——
    「这里不是仓库」是正常状态，不是调用失败。
    """
    available = git_available()
    if not target.is_repo():
        return GitStatusSnapshot(is_repo=False, git_available=available).to_dict()
    if not available:
        return GitStatusSnapshot(is_repo=True, git_available=False).to_dict()

    _, status_out, _ = _run_git(
        target,
        # -uall 把未跟踪文件逐个列出来（不折叠成目录），
        # 这样每个文件都有行数、也能按文件粒度定位。
        ["status", "--porcelain=v2", "--branch", "-z", "-uall"],
        timeout=_STATUS_TIMEOUT_S,
        max_bytes=_STATUS_MAX_BYTES,
        read_query=True,
    )
    _, unstaged_out, _ = _run_git(
        target,
        ["diff", "--numstat", "-z"],
        timeout=_STATUS_TIMEOUT_S,
        max_bytes=_STATUS_MAX_BYTES,
        read_query=True,
    )
    _, staged_out, _ = _run_git(
        target,
        ["diff", "--cached", "--numstat", "-z"],
        timeout=_STATUS_TIMEOUT_S,
        max_bytes=_STATUS_MAX_BYTES,
        read_query=True,
    )
    info = _parse_status_porcelain(status_out)
    unstaged_stats = _parse_numstat(unstaged_out)
    staged_stats = _parse_numstat(staged_out)

    files: list[GitFileChange] = []
    for entry in info.entries:
        if entry.untracked:
            files.append(
                GitFileChange(
                    path=entry.path,
                    status="untracked",
                    staged=False,
                    added=_untracked_added_lines(target, entry.path),
                )
            )
            continue
        if entry.unmerged or "U" in entry.xy or entry.xy in ("AA", "DD"):
            files.append(GitFileChange(path=entry.path, status="conflicted", staged=False))
            continue
        index_status = entry.xy[0] if entry.xy else "."
        worktree_status = entry.xy[1] if len(entry.xy) > 1 else "."
        if index_status != ".":
            added, removed = staged_stats.get(entry.path, (None, None))
            files.append(
                GitFileChange(
                    path=entry.path,
                    status=_STATUS_NAMES.get(index_status, "modified"),
                    staged=True,
                    added=added,
                    removed=removed,
                    orig_path=entry.orig,
                )
            )
        if worktree_status != ".":
            added, removed = unstaged_stats.get(entry.path, (None, None))
            files.append(
                GitFileChange(
                    path=entry.path,
                    status=_STATUS_NAMES.get(worktree_status, "modified"),
                    staged=False,
                    added=added,
                    removed=removed,
                )
            )
    snapshot = GitStatusSnapshot(
        is_repo=True,
        git_available=True,
        branch=info.branch,
        upstream=info.upstream,
        ahead=info.ahead,
        behind=info.behind,
        head_short=info.head_short,
        files=files,
    )
    snapshot.added = sum(item.added for item in files if item.added is not None)
    snapshot.removed = sum(item.removed for item in files if item.removed is not None)
    return snapshot.to_dict()


def _is_tracked(target: GitTarget, rel: str) -> bool:
    code, _, _ = _run_git(
        target,
        ["ls-files", "--error-unmatch", "--", rel],
        timeout=_DIFF_TIMEOUT_S,
        max_bytes=_SMALL_MAX_BYTES,
        read_query=True,
        check=False,
    )
    return code == 0


def get_diff(target: GitTarget, raw_path: str, *, staged: bool) -> dict[str, object]:
    """单个文件的差异。

    `staged=True` 看的是**已暂存**（索引 vs HEAD）的差异，
    否则是工作区 vs 索引的差异。未跟踪文件没有索引可比，
    这时退化成 `git diff --no-index`（和 null 比），照样给得出内容。
    """
    ensure_repo(target)
    rel = target.resolve_path(raw_path)
    if staged:
        _, out, _ = _run_git(
            target,
            # --no-ext-diff：用户配了外部 diff 驱动（如 difftastic）时，
            # 输出仍然是统一 diff 格式。
            ["diff", "--no-ext-diff", "--cached", "--", rel],
            timeout=_DIFF_TIMEOUT_S,
            max_bytes=_DIFF_MAX_BYTES,
            read_query=True,
            check=False,
        )
    else:
        _, out, _ = _run_git(
            target,
            ["diff", "--no-ext-diff", "--", rel],
            timeout=_DIFF_TIMEOUT_S,
            max_bytes=_DIFF_MAX_BYTES,
            read_query=True,
            check=False,
        )
        if not out.strip() and not _is_tracked(target, rel):
            if target.read_text(rel) is None:
                raise AppError(
                    ErrorCode.NOT_FOUND,
                    f"看不到 {rel} 的内容：它不是仓库里的普通文件",
                    status_code=404,
                    details={"path": rel},
                )
            _, out, _ = _run_git(
                target,
                [
                    "diff",
                    "--no-ext-diff",
                    "--no-index",
                    "--",
                    os.devnull,
                    rel,
                ],
                timeout=_DIFF_TIMEOUT_S,
                max_bytes=_DIFF_MAX_BYTES,
                read_query=True,
                check=False,
            )
    return {
        "path": rel,
        "diff": out.decode("utf-8", "replace"),
        "truncated": len(out) >= _DIFF_MAX_BYTES,
    }


def get_log(target: GitTarget, limit: int = 30) -> list[dict[str, object]]:
    """最近的提交记录（最多 200 条）。"""
    ensure_repo(target)
    bounded = max(1, min(int(limit), _LOG_MAX_LIMIT))
    _, out, _ = _run_git(
        target,
        [
            "log",
            f"-n{bounded}",
            "--pretty=format:%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1e",
        ],
        timeout=_LOG_TIMEOUT_S,
        max_bytes=_LOG_MAX_BYTES,
        read_query=True,
    )
    commits: list[dict[str, object]] = []
    for record in out.decode("utf-8", "replace").split("\x1e"):
        record = record.strip("\n")
        if not record.strip():
            continue
        parts = record.split("\x1f")
        if len(parts) < 5:
            continue
        commits.append(
            GitCommit(
                sha=parts[0],
                short=parts[1],
                author=parts[2],
                date=parts[3],
                subject=parts[4],
            ).to_dict()
        )
    return commits


def show_commit(target: GitTarget, revision: str, path: str | None = None) -> str:
    if revision != "HEAD" and (
        not 7 <= len(revision) <= 64 or any(char not in "0123456789abcdefABCDEF" for char in revision)
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "请输入 HEAD 或提交哈希", status_code=422)
    ensure_repo(target)
    args = ["show", "--no-ext-diff", "--no-textconv", revision]
    if path is not None:
        args[-1] = f"{revision}:{target.resolve_path(path)}"
    _, output, _ = _run_git(
        target, [*args, "--"], timeout=_LOG_TIMEOUT_S, max_bytes=_LOG_MAX_BYTES, read_query=True
    )
    return output.decode("utf-8", "replace")


def stage_paths(target: GitTarget, paths: list[str]) -> list[str]:
    """把文件加入暂存区，返回实际处理的仓库内相对路径。"""
    ensure_repo(target)
    rels = [target.resolve_path(item) for item in paths]
    if not rels:
        raise AppError(ErrorCode.VALIDATION_ERROR, "没有指定任何路径", status_code=422)
    _run_git(
        target,
        ["add", "--", *rels],
        timeout=_WRITE_TIMEOUT_S,
        max_bytes=_SMALL_MAX_BYTES,
    )
    return rels


def unstage_paths(target: GitTarget, paths: list[str]) -> list[str]:
    """把文件移出暂存区（内容不动），返回实际处理的仓库内相对路径。"""
    ensure_repo(target)
    rels = [target.resolve_path(item) for item in paths]
    if not rels:
        raise AppError(ErrorCode.VALIDATION_ERROR, "没有指定任何路径", status_code=422)
    code, _, _ = _run_git(
        target,
        ["rev-parse", "--verify", "HEAD"],
        timeout=_DIFF_TIMEOUT_S,
        max_bytes=_SMALL_MAX_BYTES,
        read_query=True,
        check=False,
    )
    if code == 0:
        _run_git(
            target,
            ["restore", "--staged", "--", *rels],
            timeout=_WRITE_TIMEOUT_S,
            max_bytes=_SMALL_MAX_BYTES,
        )
    else:
        # 还没有首个提交时没有 HEAD 可 restore，改用 rm --cached 把它挪出索引。
        _run_git(
            target,
            ["rm", "--cached", "--", *rels],
            timeout=_WRITE_TIMEOUT_S,
            max_bytes=_SMALL_MAX_BYTES,
        )
    return rels


def commit_paths(
    target: GitTarget,
    message: str,
    *,
    include_unstaged: bool = False,
) -> dict[str, object]:
    """提交暂存区里的内容，返回新提交的短哈希。

    `include_unstaged=True` 表示先把工作区所有改动也加进来（`git add -A`）。
    """
    ensure_repo(target)
    text = str(message or "").strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "提交信息不能为空", status_code=422)
    if include_unstaged:
        _run_git(
            target,
            ["add", "-A"],
            timeout=_WRITE_TIMEOUT_S,
            max_bytes=_SMALL_MAX_BYTES,
        )
    _run_git(
        target,
        ["commit", "-m", text],
        timeout=_WRITE_TIMEOUT_S,
        max_bytes=_SMALL_MAX_BYTES,
    )
    _, out, _ = _run_git(
        target,
        ["rev-parse", "--short", "HEAD"],
        timeout=_DIFF_TIMEOUT_S,
        max_bytes=_SMALL_MAX_BYTES,
        read_query=True,
    )
    return {"commit": out.decode("utf-8", "replace").strip()}


__all__ = [
    "GitCommit",
    "GitFileChange",
    "GitStatusSnapshot",
    "commit_paths",
    "ensure_repo",
    "get_diff",
    "get_log",
    "get_status",
    "git_available",
    "stage_paths",
    "unstage_paths",
]
