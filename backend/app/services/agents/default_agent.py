"""默认 Agent：新用户第一次进工作区时自动建一个能用的 Agent。

## 为什么需要

一个空的 Agent 列表对新用户是死路：聊天页没有可选对象，工作区看着像坏了。
Octop 的做法是 `default_agent.py`——用户注册后、还没有任何 Agent 时，
用 `general-assistant` 专家建一个（setup 向导还会把它钉成 `agent_id=main`）。

我们只搬**按需创建**那一半：
- 用户已经有 Agent → 什么都不做；
- 用户一个 Agent 都没有 → 用默认模板建一个。

## 为什么不挂在登录流程上

挂在登录上意味着每个新用户登录都会立刻拿到一个可能根本不想要的 Agent，
而且要改认证链路。挂在「读 Agent 列表」上则只在**真的要用**时才创建，
且创建失败不会挡住用户进工作区（见 `ensure_default_agent` 的异常处理）。

## 默认模板

`agents-orchestrator`——「协调者」角色。它天生适合当默认：
指令本身就在教模型怎么拆任务、怎么用工具、怎么在缺信息时提问，
不要求用户先懂任何领域知识。
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.evals import EVAL_AGENT_PREFIX
from app.models.entities import Agent
from app.services.agents.agent_templates import (
    DEFAULT_LOCALE,
    get_catalog,
    instantiate_agent,
    normalize_locale,
)

logger = logging.getLogger(__name__)

# 默认模板 slug。中英文两个版本都在模板库里，所以两种语言都能建。
DEFAULT_TEMPLATE_SLUG = "agents-orchestrator"

# 模板名。改动模板 slug 时这里要跟着改，否则默认 Agent 就建不出来了。
DEFAULT_AGENT_NAME = "我的助理"


def _has_agents(db: Session) -> bool:
    """当前租户是否已经有**真实** Agent。

    评测 Agent（`eval:` 开头）不算：它们在列表里默认不显示（见
    `v1/agents/crud.py` 的 `include_eval`），只跑过评测的租户进工作区仍然
    是空列表，得给他一个默认 Agent。
    """
    count = db.scalar(
        select(func.count())
        .select_from(Agent)
        .where(~Agent.name.startswith(EVAL_AGENT_PREFIX))
    )
    return (count or 0) > 0


def ensure_default_agent(
    db: Session,
    *,
    locale: str = DEFAULT_LOCALE,
) -> Agent | None:
    """确保当前租户至少有一个 Agent；没有就用默认模板建一个。

    返回新建的 Agent，或者 None（已有 Agent / 建不了）。

    **建不出来不抛异常**：默认 Agent 是锦上添花，不是进工作区的前提。
    模板缺失、租户建 Agent 被拒、正文超限……都不该让用户进不去工作区。
    """
    if _has_agents(db):
        return None

    normalized = normalize_locale(locale)
    catalog = get_catalog()
    template = catalog.get(DEFAULT_TEMPLATE_SLUG, locale=normalized)
    if template is None:
        # 模板库只有另一种语言时退回默认语言再试一次。
        fallback = catalog.get(DEFAULT_TEMPLATE_SLUG, locale=DEFAULT_LOCALE)
        if fallback is None:
            logger.warning(
                "默认模板缺失，未创建默认 Agent",
                extra={"fields": {"slug": DEFAULT_TEMPLATE_SLUG}},
            )
            return None
        template = fallback

    try:
        # with_subagents=False：默认 Agent 不连带建捆绑子代理。
        # 用户没主动创建专家，凭空多出两个子 Agent 是惊吓而不是便利。
        agent, truncated = instantiate_agent(
            db, template, name=DEFAULT_AGENT_NAME, with_subagents=False
        )
    except Exception:  # noqa: BLE001 - 默认 Agent 建不出来不能挡住用户
        logger.exception("创建默认 Agent 失败")
        return None

    db.commit()
    db.refresh(agent)
    logger.info(
        "已创建默认 Agent",
        extra={
            "fields": {
                "agent_id": agent.id,
                "template": template.slug,
                "truncated": truncated,
            }
        },
    )
    return agent
