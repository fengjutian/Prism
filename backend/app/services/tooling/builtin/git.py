"""`git.*`：平台内置的仓库操作工具。

移植自 Octop 的 git 能力（MIT License, Copyright (c) Octop contributors），
原始路径：`src/octop/infra/git/`。

## 为什么是「平台内置工具」而不是脚本

Octop 那边由 Agent 在沙箱里跑脚本操作工作区。我们这边改成平台内置工具：
调用发生在后端进程里，路径范围由 `git_repository_roots` 划定，
所有命令的参数都是**代码里写死的**（模型只能给路径和提交信息），
没有任意命令执行面。

## 治理姿态

这组工具**只在运维划定了仓库范围时才注册**（`git_repository_roots` 留空 = 不注册），
并且**不进** `DEFAULT_ALLOWED_TOOLS`：没有策略规则命中时，它们和其它用户注册的
工具一样按 deny-by-default 被拒。

理由：`git.commit` 会真的改动别人的仓库，`git.stage` 会改索引——
这类操作必须由管理员显式放行。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import ToolDefinition
from app.services.git import (
    commit_paths,
    get_diff,
    get_log,
    get_status,
    git_enabled,
    inspect_refs,
    resolve_target,
    stage_paths,
    unstage_paths,
)
from app.services.git.repo import show_commit

logger = logging.getLogger(__name__)

GIT_STATUS_TOOL = "git.status"
GIT_DIFF_TOOL = "git.diff"
GIT_LOG_TOOL = "git.log"
GIT_SHOW_TOOL = "git.show"
GIT_STAGE_TOOL = "git.stage"
GIT_UNSTAGE_TOOL = "git.unstage"
GIT_COMMIT_TOOL = "git.commit"

GIT_TOOL_NAMES = (
    *inspect_refs.TOOLS,
    GIT_STATUS_TOOL,
    GIT_DIFF_TOOL,
    GIT_LOG_TOOL,
    GIT_SHOW_TOOL,
    GIT_STAGE_TOOL,
    GIT_UNSTAGE_TOOL,
    GIT_COMMIT_TOOL,
)


@dataclass(frozen=True)
class GitTool:
    """一个 git 工具的定义。"""

    name: str
    description: str
    schema: dict[str, Any]
    read_only: bool


_REPO_PROPERTY = {
    "type": "string",
    "description": "仓库标识：仓库目录名，或范围内仓库下的相对路径。",
}

GIT_TOOLS: tuple[GitTool, ...] = (
    *(
        GitTool(name, description, inspect_refs.schema(name), True)
        for name, description in inspect_refs.TOOLS.items()
    ),
    GitTool(
        name=GIT_SHOW_TOOL,
        description="查看指定提交的变更，或读取该提交中的指定文件。",
        schema={
            "type": "object",
            "properties": {
                "repo": _REPO_PROPERTY,
                "revision": {"type": "string", "pattern": "^(HEAD|[0-9a-fA-F]{7,64})$"},
                "path": {"type": "string", "description": "仓库内相对路径，可省略。"},
            },
            "required": ["repo", "revision"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    GitTool(
        name=GIT_STATUS_TOOL,
        description="查看仓库状态：当前分支、领先/落后、哪些文件改了（新增/修改/删除）。",
        schema={
            "type": "object",
            "properties": {"repo": _REPO_PROPERTY},
            "required": ["repo"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    GitTool(
        name=GIT_DIFF_TOOL,
        description=("查看一个文件的差异内容。默认看工作区相对暂存区的改动；staged=true 时看已暂存的改动。"),
        schema={
            "type": "object",
            "properties": {
                "repo": _REPO_PROPERTY,
                "path": {
                    "type": "string",
                    "description": "仓库内的相对路径（不接受绝对路径，也不接受 ..）。",
                },
                "staged": {
                    "type": "boolean",
                    "description": "看已暂存（索引 vs HEAD）的差异，默认 false。",
                },
            },
            "required": ["repo", "path"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    GitTool(
        name=GIT_LOG_TOOL,
        description="查看最近的提交记录（哈希、作者、日期、标题）。",
        schema={
            "type": "object",
            "properties": {
                "repo": _REPO_PROPERTY,
                "limit": {
                    "type": "integer",
                    "description": "返回多少条，默认 20，最多 200。",
                },
            },
            "required": ["repo"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    GitTool(
        name=GIT_STAGE_TOOL,
        description="把文件加入暂存区（不提交）。",
        schema={
            "type": "object",
            "properties": {
                "repo": _REPO_PROPERTY,
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "仓库内的相对路径列表。",
                },
            },
            "required": ["repo", "paths"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    GitTool(
        name=GIT_UNSTAGE_TOOL,
        description="把文件移出暂存区（文件内容不变）。",
        schema={
            "type": "object",
            "properties": {
                "repo": _REPO_PROPERTY,
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "仓库内的相对路径列表。",
                },
            },
            "required": ["repo", "paths"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    GitTool(
        name=GIT_COMMIT_TOOL,
        description=(
            "提交暂存区里的内容。提交信息必须写清楚做了什么；"
            "include_unstaged=true 会先把工作区所有改动一起加进来。"
        ),
        schema={
            "type": "object",
            "properties": {
                "repo": _REPO_PROPERTY,
                "message": {"type": "string", "description": "提交信息。"},
                "include_unstaged": {
                    "type": "boolean",
                    "description": "是否连同未暂存的改动一起提交，默认 false。",
                },
            },
            "required": ["repo", "message"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
)


def git_tool_specs() -> list[dict[str, Any]]:
    """给模型看的工具规格。"""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.schema,
            },
        }
        for tool in GIT_TOOLS
    ]


def ensure_git_tools(db: Session) -> list[str]:
    """把 git 工具注册到**当前租户**的工具表，返回新建的工具名。

    只在划定了仓库范围时才注册（`git_repository_roots` 留空 = 不开放 git 能力）。
    默认**停用**：git 写操作会改动别人的仓库，该由管理员在工具页显式启用。
    """
    if not git_enabled():
        return []
    created: list[str] = []
    for tool in GIT_TOOLS:
        existing = db.scalar(select(ToolDefinition).where(ToolDefinition.name == tool.name))
        if existing is not None:
            continue
        try:
            with db.begin_nested():
                db.add(
                    ToolDefinition(
                        name=tool.name,
                        description=tool.description,
                        input_schema=tool.schema,
                        execution_type="builtin",
                        # 注册本身就是显式授权（配置开关已开）；
                        # 但**策略仍然 deny-by-default**：没有放行规则，
                        # 模型照样看不见它。
                        enabled=True,
                        read_only=tool.read_only,
                        timeout_seconds=120.0,
                    )
                )
                created.append(tool.name)
        except IntegrityError:
            # 并发下另一个请求已经建好了
            logger.debug("git tool already registered by another request")
    return created


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def _paths_of(arguments: dict[str, Any]) -> list[str]:
    raw = arguments.get("paths")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise AppError(ErrorCode.VALIDATION_ERROR, "没有指定任何路径", status_code=422)
    return [str(item) for item in raw]


_READ_ONLY_GIT_TOOLS = frozenset(tool.name for tool in GIT_TOOLS if tool.read_only)


def run_git_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    directory_root: Path | None = None,
    directory_access: str | None = None,
) -> dict[str, Any]:
    """执行一个 git 工具。

    路径越界、参数非法一律由服务层抛 `AppError`（422），这里不吞。
    `directory_root` 是 Agent 目录隔离开启时的授权目录：所有目标仓库必须
    解析到该目录之内；写操作还要求该 Agent 拥有 edit 权限。
    """
    if directory_root is not None and tool_name not in _READ_ONLY_GIT_TOOLS and directory_access != "edit":
        raise AppError(
            ErrorCode.POLICY_DENIED,
            "该 Agent 的本地目录权限为只读，不能执行 git 写操作",
            status_code=403,
        )

    def _target_of(arguments: dict[str, Any]):
        return resolve_target(str(arguments.get("repo") or ""), within=directory_root)

    if tool_name in inspect_refs.TOOLS:
        return inspect_refs.inspect(_target_of(arguments), tool_name, arguments)
    if tool_name == GIT_SHOW_TOOL:
        target = _target_of(arguments)
        return {"text": show_commit(target, arguments["revision"], arguments.get("path"))}
    if tool_name == GIT_STATUS_TOOL:
        target = _target_of(arguments)
        status = get_status(target)
        if not status.get("is_repo"):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"{target.root} 不是 git 仓库",
                status_code=422,
                details={"repo": str(target.root)},
            )
        status["repo"] = str(target.root)
        return status
    if tool_name == GIT_DIFF_TOOL:
        target = _target_of(arguments)
        diff = get_diff(
            target,
            str(arguments.get("path") or ""),
            staged=bool(arguments.get("staged")),
        )
        diff["repo"] = str(target.root)
        return diff
    if tool_name == GIT_LOG_TOOL:
        target = _target_of(arguments)
        limit = int(arguments.get("limit") or 20)
        return {"repo": str(target.root), "commits": get_log(target, limit)}
    if tool_name == GIT_STAGE_TOOL:
        target = _target_of(arguments)
        staged = stage_paths(target, _paths_of(arguments))
        return {"repo": str(target.root), "staged": staged}
    if tool_name == GIT_UNSTAGE_TOOL:
        target = _target_of(arguments)
        unstaged = unstage_paths(target, _paths_of(arguments))
        return {"repo": str(target.root), "unstaged": unstaged}
    if tool_name == GIT_COMMIT_TOOL:
        target = _target_of(arguments)
        result = commit_paths(
            target,
            str(arguments.get("message") or ""),
            include_unstaged=bool(arguments.get("include_unstaged")),
        )
        result["repo"] = str(target.root)
        return result
    raise AppError(ErrorCode.VALIDATION_ERROR, f"未知的 git 工具：{tool_name}", status_code=422)


__all__ = [
    "GIT_TOOLS",
    "GIT_TOOL_NAMES",
    "ensure_git_tools",
    "git_tool_specs",
    "run_git_tool",
]
