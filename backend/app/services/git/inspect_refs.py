"""Bounded read-only Git inventory. Only validated commit IDs reach Git."""

from __future__ import annotations

import re

from app.core.errors import AppError, ErrorCode
from app.services.git import history_reports
from app.services.git.performance_audit import audit_repository
from app.services.git.repo import _run_git, ensure_repo
from app.services.git.target import GitTarget

TOOLS = {
    "git.performance_audit": "只读检查仓库提交中的性能线索，返回技术栈、文件位置和覆盖范围，不运行项目。",
    **{k: v[0] for k, v in history_reports.GIT.items()},
    "git.untracked_files": "列出 Git 未跟踪文件路径，排除已忽略项。",
    "git.deleted_files": "列出 Git 工作区已删除但尚未暂存删除的文件路径。",
    "git.staged_files": "查看 Git 暂存区待提交文件路径，排除未解决的冲突。",
    "git.conflicts": "列出 Git 索引中尚未解决的冲突文件路径。",
    "git.branches": "查看本地 Git 分支、当前分支及其提交 ID。",
    "git.tags": "列出本地 Git 标签和对象 ID，不访问远程仓库。",
    "git.tracked_files": "列出当前索引中的跟踪文件路径，不读取文件内容。",
    "git.changed_files": "列出 HEAD 或指定提交相对第一父提交变更的文件路径。",
}
_REVISION = r"^(HEAD|[0-9a-fA-F]{7,64})$"
_MAX_BYTES = 512 * 1024


def schema(name: str) -> dict:
    if name in history_reports.GIT:
        return history_reports.schema(name)
    props = {
        "repo": {"type": "string", "minLength": 1, "maxLength": 1024},
        "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
    }
    if name == "git.performance_audit":
        del props["limit"]
    if name in {"git.changed_files", "git.performance_audit"}:
        props["revision"] = {"type": "string", "pattern": _REVISION, "default": "HEAD"}
    return {"type": "object", "properties": props, "required": ["repo"], "additionalProperties": False}


def inspect(target: GitTarget, name: str, arguments: dict) -> dict:
    ensure_repo(target)
    if name == "git.performance_audit":
        return audit_repository(target, arguments.get("revision", "HEAD"))
    if name in history_reports.GIT:
        return history_reports.report(target, name, arguments)
    limit = max(1, min(500, int(arguments.get("limit", 100))))
    refs = name in {"git.branches", "git.tags"}
    if refs:
        prefix = "refs/heads/" if name == "git.branches" else "refs/tags/"
        args = [
            "for-each-ref",
            f"--count={limit + 1}",
            "--sort=refname",
            "--format=%(refname:strip=2)%00%(objectname)%00%(HEAD)",
            prefix,
        ]
    elif name == "git.tracked_files":
        args = ["ls-files", "--cached", "--deduplicate", "-z", "--"]
    elif name == "git.untracked_files":
        args = ["ls-files", "--others", "--exclude-standard", "-z", "--"]
    elif name == "git.deleted_files":
        args = ["ls-files", "--deleted", "--deduplicate", "-z", "--"]
    elif name in {"git.staged_files", "git.conflicts"}:
        diff_filter = "U" if name == "git.conflicts" else "u"
        args = [
            "diff",
            "--cached",
            "--name-only",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            f"--diff-filter={diff_filter}",
            "-z",
            "--",
        ]
    else:
        revision = arguments.get("revision", "HEAD")
        if not re.fullmatch(_REVISION, revision):
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "请提供 HEAD 或 7 至 64 位十六进制提交 ID。", status_code=422
            )
        args = [
            "diff-tree",
            "--root",
            "--no-commit-id",
            "--name-only",
            "--no-renames",
            "--no-ext-diff",
            "--diff-merges=first-parent",
            "-r",
            "-z",
            revision,
            "--",
        ]
    _, raw, _ = _run_git(target, args, timeout=20, max_bytes=_MAX_BYTES + 1, read_query=True)
    sep = b"\n" if refs else b"\x00"
    rows = raw[:_MAX_BYTES].split(sep)[:-1]
    items = []
    for row in rows[:limit]:
        text = row.decode("utf8", errors="replace")
        if refs:
            ref, oid, head = text.split("\0")
            items.append({"name": ref, "oid": oid, "current": head == "*"})
        else:
            items.append({"path": text})
    return {"items": items, "truncated": len(raw) > _MAX_BYTES or len(rows) > limit}
