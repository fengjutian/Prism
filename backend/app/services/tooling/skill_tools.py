"""`skill.*`：平台内置的技能管理工具。

移植自 Octop 的 skill-manager 技能（MIT License, Copyright (c) Octop contributors），
原始路径：`src/octop/infra/agents/builtin_skills/skill-manager/`。

## 形态上的改动，以及为什么

Octop 的 skill-manager 是**一个技能 + 一个脚本**：脚本跑在隔离容器里，
直接操作工作区的 `skills/` 目录。

我们把它改成**一组平台内置工具**：调用发生在后端进程里，产物直接落到
数据库里的技能（走既有的 `skill_package` 安装链）。

这个改动不是偷懒，是安全边界决定的：

- 脚本方案要把 API Key 注入容器。容器是隔离的，但凭据进容器就多了一条泄露路径，
  而凭据泄露等于整个租户沦陷。
- 工具方案没有任意命令执行面：模型能做的只有「装一个技能 / 删一个技能」，
  具体动作由后端代码决定，走的是和前端一样的服务层。

Octop 的**提示词**（SKILL.md）也一并搬了，改写成我们平台的语义。

## 治理姿态

这组工具**默认停用**（`enabled=false`），并且**不进** `DEFAULT_ALLOWED_TOOLS`：
没有策略规则命中时，它们和其它用户注册的工具一样按 deny-by-default 被拒。

理由：`skill.install` 会往外网取内容并往数据库写技能，`skill.inspect` 会发起外网请求——
这些都得由管理员显式放行，而不是随平台一起默认开启。
"""

from __future__ import annotations

import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Skill, ToolDefinition
from app.services.skills_catalog import skill_package
from app.services.skills_catalog import skills as skill_service
from app.services.skills_catalog.skill_source import SkillSourceError, collect_candidates

logger = logging.getLogger(__name__)

SKILL_LIST_TOOL = "skill.list"
SKILL_SEARCH_TOOL = "skill.search"
SKILL_INSPECT_TOOL = "skill.inspect"
SKILL_INSTALL_TOOL = "skill.install"
SKILL_REMOVE_TOOL = "skill.remove"

SKILL_TOOL_NAMES = (
    SKILL_LIST_TOOL,
    SKILL_SEARCH_TOOL,
    SKILL_INSPECT_TOOL,
    SKILL_INSTALL_TOOL,
    SKILL_REMOVE_TOOL,
)


@dataclass(frozen=True)
class SkillTool:
    """一个技能管理工具的定义。"""

    name: str
    description: str
    schema: dict[str, Any]
    read_only: bool


SKILL_TOOLS: tuple[SkillTool, ...] = (
    SkillTool(
        name=SKILL_LIST_TOOL,
        description="列出当前租户已安装的技能（名称、描述、启用状态）。",
        schema={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        read_only=True,
    ),
    SkillTool(
        name=SKILL_SEARCH_TOOL,
        description="在技能市场（SkillHub）里搜索可安装的技能包。",
        schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "关键词；留空列出市场里的全部条目。",
                },
            },
            "additionalProperties": False,
        },
        read_only=True,
    ),
    SkillTool(
        name=SKILL_INSPECT_TOOL,
        description=(
            "检查一个技能来源（地址、git 仓库或 skillhub:slug），"
            "看它包含哪些技能、名字与体积是多少。**不会安装任何东西。**"
        ),
        schema={
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": (
                        "来源：https 地址（zip/tar/SKILL.md）、git+<仓库地址>、"
                        "GitHub 页面地址，或 skillhub:<slug>。"
                    ),
                },
                "subpath": {
                    "type": "string",
                    "description": "仓库里的子目录（技能在仓库子目录里时用）。",
                },
            },
            "required": ["source"],
            "additionalProperties": False,
        },
        read_only=True,
    ),
    SkillTool(
        name=SKILL_INSTALL_TOOL,
        description=(
            "从来源安装技能到当前租户。来源支持 https 地址（zip/tar/SKILL.md）、"
            "git 仓库、GitHub 页面地址与 skillhub:<slug>。"
            "同名技能已存在时会失败——先问用户是否要替换。"
        ),
        schema={
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "来源（同 skill.inspect）。"},
                "subpath": {"type": "string", "description": "仓库里的子目录。"},
            },
            "required": ["source"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
    SkillTool(
        name=SKILL_REMOVE_TOOL,
        description=("删除当前租户的一个技能（按名称）。仍被 Agent 引用的技能删不掉——先在那些 Agent 里移除它。"),
        schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "要删除的技能名。"},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        read_only=False,
    ),
)


def skill_tool_specs() -> list[dict[str, Any]]:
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
        for tool in SKILL_TOOLS
    ]


def ensure_skill_tools(db: Session) -> list[str]:
    """把技能管理工具注册到**当前租户**的工具表，返回新建的工具名。

    默认**停用**：这一组工具会往外网取东西、会写数据库，
    该由管理员在工具页显式启用，而不是随平台一起默认开启。

    这道开关自己判，不依赖调用方：设置页改完会直接调这个函数重新扫一遍，
    关着的时候它必须是空操作。
    """
    from app.core.config import settings

    if not settings.skill_manager_tools_enabled:
        return []
    created: list[str] = []
    for tool in SKILL_TOOLS:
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
            logger.debug("skill tool already registered by another request")
    return created


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def _list_skills(db: Session) -> dict[str, Any]:
    rows = db.scalars(select(Skill).order_by(Skill.name)).all()
    return {
        "count": len(rows),
        "skills": [
            {
                "name": item.name,
                "description": item.description,
                "enabled": item.enabled,
                "source": item.package_source,
            }
            for item in rows
        ],
        "hint": "安装用 skill.install，删除用 skill.remove。",
    }


def _search_market(query: str) -> dict[str, Any]:
    entries = skill_package.list_hub_entries(query)
    return {
        "count": len(entries),
        "entries": [entry.to_dict() for entry in entries],
        "hint": '安装市场条目：skill.install(source="skillhub:<id>")。',
    }


def _inspect_source(source: str, subpath: str) -> dict[str, Any]:
    workdir = Path(tempfile.mkdtemp(prefix="skill-inspect-"))
    try:
        candidates = collect_candidates(source, subpath=subpath, workdir=workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return {
        "count": len(candidates),
        "skills": [
            {
                "name": item.name,
                "description": item.description,
                "files": item.files,
                "bytes": item.bytes,
            }
            for item in candidates
        ],
        "hint": "确认无误后用 skill.install 安装同样的来源。",
    }


def _install_from_source(db: Session, source: str, subpath: str) -> dict[str, Any]:
    workdir = Path(tempfile.mkdtemp(prefix="skill-install-"))
    try:
        candidates = collect_candidates(source, subpath=subpath, workdir=workdir)
        installed: list[dict[str, Any]] = []
        for candidate in candidates:
            skill = skill_package.install_from_directory(
                db,
                candidate.root,
                source_label=candidate.source,
            )
            installed.append(
                {
                    "name": skill.name,
                    "description": skill.description,
                    "files": candidate.files,
                    "bytes": candidate.bytes,
                }
            )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return {
        "count": len(installed),
        "installed": installed,
        "hint": "新装的技能默认不绑定任何 Agent；要生效请在 Agent 里绑定它。",
    }


def _remove_skill(db: Session, name: str, *, agent_id: str | None) -> dict[str, Any]:
    skill = db.scalar(select(Skill).where(Skill.name == name))
    if skill is None:
        raise AppError(ErrorCode.NOT_FOUND, f"没有名为 {name} 的技能", status_code=404)
    referencing = skill_service.find_referencing_agents(db, skill.name)
    if referencing:
        names = "、".join(agent.name for agent in referencing)
        raise AppError(
            ErrorCode.CONFLICT,
            f"技能 {skill.name} 正被 {len(referencing)} 个 Agent 引用（{names}），请先在这些 Agent 里移除它",
            status_code=409,
            details={
                "skill": skill.name,
                "referenced_by": [{"id": agent.id, "name": agent.name} for agent in referencing],
            },
        )
    skill_package.remove_package_files(skill.package_dir or "")
    db.delete(skill)
    db.flush()
    return {"removed": skill.name}


def run_skill_tool(
    db: Session,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """执行一个技能管理工具。

    写操作（install / remove）走的是和前端接口一样的服务层，
    所以「有 Agent 引用就删不掉」「同名技能不覆盖」这些规则是一致的。
    """
    if tool_name == SKILL_LIST_TOOL:
        return _list_skills(db)
    if tool_name == SKILL_SEARCH_TOOL:
        return _search_market(str(arguments.get("query") or ""))
    if tool_name == SKILL_INSPECT_TOOL:
        try:
            return _inspect_source(str(arguments.get("source") or ""), str(arguments.get("subpath") or ""))
        except SkillSourceError as exc:
            raise AppError(exc.code, exc.message, status_code=exc.status_code) from exc
    if tool_name == SKILL_INSTALL_TOOL:
        try:
            return _install_from_source(
                db, str(arguments.get("source") or ""), str(arguments.get("subpath") or "")
            )
        except SkillSourceError as exc:
            raise AppError(exc.code, exc.message, status_code=exc.status_code) from exc
    if tool_name == SKILL_REMOVE_TOOL:
        return _remove_skill(db, str(arguments.get("name") or ""), agent_id=agent_id)
    raise AppError(ErrorCode.VALIDATION_ERROR, f"未知的技能管理工具：{tool_name}", status_code=422)
