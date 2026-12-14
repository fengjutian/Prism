"""Skill：可复用的指令包。

注入策略：

- 只在拼上下文时并入 system prompt，因此天然受 `CONTEXT_MAX_CHARS` 约束；
- 另有 `SKILL_MAX_CHARS` 专门限制技能内容本身，避免少数技能挤占全部历史预算；
- 缺失或停用的技能**跳过而不是报错**，让历史 Agent 不会因为技能被改而不可用。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import runtime_config
from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, Skill
from app.services.agents.agent_releases import EffectiveAgent

logger = logging.getLogger(__name__)

TRUNCATED_MARKER = "\n…（技能内容已截断）\n"


def assert_skills_exist(db: Session, names: list[str] | None) -> None:
    """创建/更新 Agent 时校验引用，避免挂上不存在的技能。"""
    if not names:
        return

    found = set(db.scalars(select(Skill.name).where(Skill.name.in_(names))).all())
    missing = [name for name in names if name not in found]
    if missing:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"技能不存在: {', '.join(missing)}",
            status_code=422,
            details={"missing": missing},
        )


def inactive_skills(db: Session, names: list[str] | None) -> list[str]:
    """存在的技能里，**已停用**的那些（保持传入顺序）。

    回滚用得上：停用不构成 422（那是管理员的选择），但恢复配置后
    这些技能不会生效——不说出来，用户会以为回滚没生效或技能丢了。
    """
    if not names:
        return []
    rows = db.execute(select(Skill.name, Skill.enabled).where(Skill.name.in_(names))).all()
    disabled = {name for name, enabled in rows if not enabled}
    return [name for name in names if name in disabled]


def find_referencing_agents(db: Session, name: str) -> list[Agent]:
    """找出引用了该技能名称的 Agent。

    Agent 用**名称**引用技能（`skill_names` 存 JSON 数组），没有外键，
    所以「谁在用这个技能」只能在应用层判断。

    这里刻意走**实体查询**而不是 `select(Agent.id, ...)`：
    租户过滤是挂在 ORM 实体上的 `with_loader_criteria`，只取列的写法
    不一定会带上它——那就会变成跨租户泄漏。宁可多取几列，也不冒这个险。

    代价是线性扫描本租户的 Agent。技能删除是低频的运维动作，
    这个代价可以接受；真要优化，应该给 `skill_names` 建关联表，
    而不是在这里写一条跨数据库不兼容的 JSON 查询。
    """
    if not name:
        return []
    agents = db.scalars(select(Agent).order_by(Agent.name)).all()
    return [agent for agent in agents if name in (agent.skill_names or [])]


def compose_system_prompt(db: Session, agent: Agent) -> tuple[str, list[str]]:
    """把 Agent 的基础 prompt 与技能指令拼成最终 system prompt。

    返回 (system_prompt, 实际生效的技能名)。
    """
    prompt, applied, _ = compose_system_prompt_parts(db, agent)
    return prompt, applied


def compose_system_prompt_parts(db: Session, agent: Agent | EffectiveAgent) -> tuple[str, list[str], int]:
    """拼 system prompt，并额外报出**技能部分**的字符数。

    返回 (system_prompt, 实际生效的技能名, 技能部分的字符数)。

    技能部分的字符数用于上下文占用分解——要回答「system 里的空间被谁吃了」，
    光看 system 总长没用：Agent 提示词、技能、模式提示、记忆、摘要
    挤在同一条消息里，必须分开量。
    """
    base = agent.system_prompt or ""
    names = list(agent.skill_names or [])
    if not names:
        return base, [], 0

    skills = {skill.name: skill for skill in db.scalars(select(Skill).where(Skill.name.in_(names))).all()}

    budget = max(0, runtime_config.get_setting("skill_max_chars"))
    sections: list[str] = []
    applied: list[str] = []
    used = 0

    for name in names:
        skill = skills.get(name)
        if skill is None:
            logger.warning("skill missing, skipped", extra={"fields": {"skill": name}})
            continue
        if not skill.enabled:
            logger.info("skill disabled, skipped", extra={"fields": {"skill": name}})
            continue

        block = f"## Skill: {skill.name}\n{skill.instructions.strip()}\n"
        remaining = budget - used
        if remaining <= len(TRUNCATED_MARKER) + 40:
            break

        if len(block) > remaining:
            block = block[: remaining - len(TRUNCATED_MARKER)] + TRUNCATED_MARKER
            sections.append(block)
            applied.append(name)
            break

        sections.append(block)
        applied.append(name)
        used += len(block)

    if not sections:
        return base, [], 0
    skills_text = "\n".join(sections)
    return f"{base}\n\n" + skills_text, applied, len(skills_text)
