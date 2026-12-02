"""按人设创建 Agent。

与「Agent 模板」那条路（`app/services/agent_templates.py`）是**并列**的两条
创建入口，不是替代关系：

- 模板给人设之外的**职能**（后端架构师、GIS 分析师……），正文来自磁盘；
- MBTI 人设给的是**性格**（INTJ 建筑师、INFP 调停者……），正文来自内置档案。

两者创建出来的都是**普通的 Agent**：在 `agents` 表里占一行，可编辑、可存
版本、可绑技能与凭据、可被 `spawn_subagent` 派活。人设只在**创建那一刻**
生效——本版刻意不给 `agents` 表加 `persona_mbti` 列，所以创建完之后它就
是一个普通 Agent 了。

超长正文按 `settings.system_prompt_limit` 截断（与模板那条路同一个上限），
并在响应里说明截断了多少——不能悄悄丢内容。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent
from app.services.persona.loader import PersonaLoader
from app.services.persona.mbti_profiles import MBTIProfile
from app.services.secrets import assert_secrets_exist
from app.services.skills import assert_skills_exist

# 截断标记。中文，且说清楚被截断的是什么。
TRUNCATION_MARKER = "\n…（人设正文过长，已截断）\n"


def system_prompt_limit() -> int:
    """system prompt 的实际上限（与 DTO 校验、模板截断同源）。"""
    return settings.system_prompt_limit


def truncate_prompt(content: str) -> tuple[str, bool]:
    """把人设正文截到 system prompt 上限，返回 (正文, 是否被截断)。"""
    limit = system_prompt_limit()
    if len(content) <= limit:
        return content, False
    keep = limit - len(TRUNCATION_MARKER)
    return content[:keep] + TRUNCATION_MARKER, True


def instantiate_agent(
    db: Session,
    profile: MBTIProfile,
    *,
    name: str | None = None,
    description: str | None = None,
    model: str | None = None,
    skill_names: list[str] | None = None,
    secret_names: list[str] | None = None,
    user_display: str = "User",
) -> tuple[Agent, bool, str]:
    """按人设创建一个 Agent，返回 (Agent, 正文是否被截断, 人设正文)。

    调用方负责存版本、写审计与提交事务——这里只管建行。

    `description` 会**追加到人设正文末尾**（自定义段落），这样用户写的
    描述不会被人设正文盖掉；同时也写进 Agent 的 description 字段。
    """
    skills = list(skill_names or [])
    secrets = list(secret_names or [])
    assert_skills_exist(db, skills)
    assert_secrets_exist(db, secrets)

    agent_name = (name or profile.name_zh).strip() or profile.name_zh
    persona_text = PersonaLoader().render(
        mbti=profile.code,
        agent_name=agent_name,
        user_display=user_display,
        custom=(description or "").strip(),
    )
    prompt, truncated = truncate_prompt(persona_text)

    agent = Agent(
        name=agent_name[:120],
        description=(description if description is not None else profile.summary_zh)[:2000],
        system_prompt=prompt,
        model=model or settings.model_name,
        skill_names=skills,
        secret_names=secrets,
    )
    db.add(agent)
    db.flush()
    return agent, truncated, persona_text


def validate_agent_name(name: str | None) -> str | None:
    """校验 Agent 名称长度（其余字段由 DTO 负责）。"""
    if name is None:
        return None
    if len(name) > 120:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"Agent 名称过长（{len(name)}/120 字符）",
            status_code=422,
            details={"name": name},
        )
    return name
