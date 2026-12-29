"""Agent 运行前能力诊断：只读地解释“配置了什么、实际能用什么”。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.tool_scope import permits, resolve_access, scope_of
from app.models.entities import Agent, Secret, Skill, ToolDefinition
from app.services.governance.policy import PolicyEngine
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.shared.dependencies import _dependencies


@dataclass(frozen=True)
class CapabilityReadiness:
    status: Literal["ready", "degraded"]
    active_skills: tuple[str, ...]
    missing_skills: tuple[str, ...]
    disabled_skills: tuple[str, ...]
    available_tools: tuple[str, ...]
    denied_tools: tuple[str, ...]
    unavailable_tools: tuple[str, ...]
    missing_secrets: tuple[str, ...]
    tool_scope: Literal["bound", "all_enabled"]
    tool_issues: dict[str, str] = field(default_factory=dict)
    approval_tools: tuple[str, ...] = ()


def inspect_capability_readiness(db: Session, agent: Agent) -> CapabilityReadiness:
    skill_names = tuple(dict.fromkeys(agent.skill_names or []))
    skills = (
        {skill.name: skill for skill in db.scalars(select(Skill).where(Skill.name.in_(skill_names))).all()}
        if skill_names
        else {}
    )
    missing_skills = tuple(name for name in skill_names if name not in skills)
    disabled_skills = tuple(name for name in skill_names if name in skills and not skills[name].enabled)
    active_skills = tuple(name for name in skill_names if name in skills and skills[name].enabled)

    enabled_tools = ToolRegistry(db).list_enabled()
    bound_tools = set(agent.tool_names or [])
    enabled_tool_names = {tool.name for tool in enabled_tools}
    absent = bound_tools - enabled_tool_names
    disabled = (
        set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(absent)))) if absent else set()
    )
    issues = {name: "tool_disabled" if name in disabled else "tool_not_found" for name in sorted(absent)}
    approval_tools = []
    candidates = [tool for tool in enabled_tools if permits(agent, tool.name)]
    engine = PolicyEngine(db)
    available_tools: list[str] = []
    denied_tools: list[str] = []
    missing = _dependencies(candidates)
    for tool in candidates:
        access = resolve_access(engine, agent, tool, missing.get(tool.name))
        if access.available:
            available_tools.append(tool.name)
            if access.requires_approval:
                approval_tools.append(tool.name)
        else:
            issues[tool.name] = access.error_code or "tool_unavailable"
            if access.error_code == "policy_denied":
                denied_tools.append(tool.name)
    unavailable_tools = tuple(
        sorted(absent | {name for name, code in issues.items() if code == "dependency_missing"})
    )

    secret_names = tuple(dict.fromkeys(agent.secret_names or []))
    existing_secrets = (
        set(db.scalars(select(Secret.name).where(Secret.name.in_(secret_names))).all()) if secret_names else set()
    )
    missing_secrets = tuple(name for name in secret_names if name not in existing_secrets)

    degraded = bool(missing_skills or disabled_skills or denied_tools or unavailable_tools or missing_secrets)
    return CapabilityReadiness(
        status="degraded" if degraded else "ready",
        tool_issues=issues,
        approval_tools=tuple(approval_tools),
        active_skills=active_skills,
        missing_skills=missing_skills,
        disabled_skills=disabled_skills,
        available_tools=tuple(available_tools),
        denied_tools=tuple(denied_tools),
        unavailable_tools=unavailable_tools,
        missing_secrets=missing_secrets,
        tool_scope="bound" if scope_of(agent) != "all_allowed" else "all_enabled",
    )


def _unavailable_notices(report):
    labels = {"tool_disabled": "已停用工具", "tool_not_found": "未注册工具", "dependency_missing": "缺少运行依赖"}
    for code, label in labels.items():
        tools = [n for n in report.unavailable_tools if report.tool_issues.get(n, "tool_not_found") == code]
        if tools:
            yield f"{label}：{'、'.join(tools)}。"


def capability_user_notice(report: CapabilityReadiness) -> str:
    """生成给用户看的工具权限提示；仅覆盖工具拒绝和未安装/停用。"""
    issues: list[str] = []
    if report.denied_tools:
        issues.append(f"当前 Agent 没有调用以下工具的权限：{'、'.join(report.denied_tools)}。")
    issues.extend(_unavailable_notices(report))
    if not issues:
        return ""
    return "运行能力提示：" + "".join(issues)


def capability_warning(report: CapabilityReadiness) -> str:
    """生成给模型看的短提示；只写显式配置的缺口，避免全局工具目录污染上下文。"""
    issues: list[str] = []
    if report.missing_skills:
        issues.append(f"缺失技能：{', '.join(report.missing_skills)}")
    if report.disabled_skills:
        issues.append(f"已停用技能：{', '.join(report.disabled_skills)}")
    if report.tool_scope == "bound" and report.denied_tools:
        issues.append(f"未授权工具：{', '.join(report.denied_tools)}")
    issues.extend(_unavailable_notices(report))
    if report.missing_secrets:
        issues.append(f"缺失凭据：{', '.join(report.missing_secrets)}")
    if not issues:
        return ""
    return (
        "[运行能力限制]\n"
        + "；".join(issues)
        + "。不要声称已经使用这些能力完成任务；说明限制，并在仍可完成时采用可用能力继续。"
    )
