"""Agent 运行前能力诊断：只读地解释“配置了什么、实际能用什么”。"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Agent, Secret, Skill
from app.services.governance.policy import PolicyEngine
from app.services.tooling.core.registry import ToolRegistry


@dataclass(frozen=True)
class CapabilityReadiness:
    status: str
    active_skills: tuple[str, ...]
    missing_skills: tuple[str, ...]
    disabled_skills: tuple[str, ...]
    available_tools: tuple[str, ...]
    denied_tools: tuple[str, ...]
    missing_secrets: tuple[str, ...]
    tool_scope: str


def inspect_capability_readiness(db: Session, agent: Agent) -> CapabilityReadiness:
    skill_names = tuple(dict.fromkeys(agent.skill_names or []))
    skills = {
        skill.name: skill
        for skill in db.scalars(select(Skill).where(Skill.name.in_(skill_names))).all()
    } if skill_names else {}
    missing_skills = tuple(name for name in skill_names if name not in skills)
    disabled_skills = tuple(name for name in skill_names if name in skills and not skills[name].enabled)
    active_skills = tuple(name for name in skill_names if name in skills and skills[name].enabled)

    enabled_tools = ToolRegistry(db).list_enabled()
    bound_tools = set(agent.tool_names or [])
    candidates = [tool for tool in enabled_tools if not bound_tools or tool.name in bound_tools]
    engine = PolicyEngine(db)
    available_tools: list[str] = []
    denied_tools: list[str] = []
    for tool in candidates:
        target = available_tools if engine.evaluate_tool(agent_id=agent.id, tool=tool).allowed else denied_tools
        target.append(tool.name)

    secret_names = tuple(dict.fromkeys(agent.secret_names or []))
    existing_secrets = set(
        db.scalars(select(Secret.name).where(Secret.name.in_(secret_names))).all()
    ) if secret_names else set()
    missing_secrets = tuple(name for name in secret_names if name not in existing_secrets)

    degraded = bool(missing_skills or disabled_skills or denied_tools or missing_secrets)
    return CapabilityReadiness(
        status="degraded" if degraded else "ready",
        active_skills=active_skills,
        missing_skills=missing_skills,
        disabled_skills=disabled_skills,
        available_tools=tuple(available_tools),
        denied_tools=tuple(denied_tools),
        missing_secrets=missing_secrets,
        tool_scope="bound" if bound_tools else "all_enabled",
    )
