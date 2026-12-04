"""MBTI 人设：16 型档案、28 题测评，以及按人设创建 Agent。

这个包提供的是**创建时**的人设：用户挑一个类型（或先测出来），平台渲染
一段 persona 正文当作 Agent 的 system prompt，创建出一个普通 Agent。

本版刻意**不给 `agents` 表加 `persona_mbti` 列**：人设只在创建那一刻生效，
创建出来之后它就是一个普通 Agent——可编辑、可绑技能、可存版本。
运行时切换人设是另一回事，不在这版里。

数据与渲染移植自 Octop（MIT），见 docs/features/agents/persona-mbti.md。
"""

from __future__ import annotations

from app.services.persona.creator import (
    instantiate_agent,
    system_prompt_limit,
    truncate_prompt,
)
from app.services.persona.loader import (
    PersonaLoader,
    render_persona_template,
    require_profile,
    resolve_persona_code,
    score_answers,
)
from app.services.persona.mbti_profiles import (
    DIMENSION_POLES,
    DIMENSIONS,
    MBTIBehaviorMapping,
    MBTIDimensions,
    MBTIProfile,
    MBTIQuestion,
    get_all_profiles,
    get_profile,
    get_question,
    get_questions,
    question_ids,
)

__all__ = [
    "DIMENSION_POLES",
    "DIMENSIONS",
    "MBTIBehaviorMapping",
    "MBTIDimensions",
    "MBTIProfile",
    "MBTIQuestion",
    "PersonaLoader",
    "get_all_profiles",
    "get_profile",
    "get_question",
    "get_questions",
    "instantiate_agent",
    "question_ids",
    "render_persona_template",
    "require_profile",
    "resolve_persona_code",
    "score_answers",
    "system_prompt_limit",
    "truncate_prompt",
]
