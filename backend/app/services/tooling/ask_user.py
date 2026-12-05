"""内置工具 ``ask_user_question``：把「拿不准」变成一次可回答的暂停。

移植自 octop-harness 的同名工具，但落地方式不同：那边靠 LangGraph 的
``interrupt`` + HITL 中间件；我们复用**已有的审批暂停**——工具带
``requires_approval=True``，调用时网关落一条 ``ToolApproval`` 并让运行进入
``waiting_approval``。

回答走 ``POST /api/v1/approvals/{id}/answer``：把答案当作这次工具调用的结果
续跑，**不真正执行工具本体**。工具本体的返回值只是在「没有交互通道时」
（headless / 定时任务 / 被通用审批端点批准）的兜底文案。

为什么值得有这个工具：长任务里最贵的错误是「猜错了方向，做了两百行才发现」。
让模型在真正的岔路口停下来问一句，比让它自由发挥后再返工便宜得多。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition

logger = logging.getLogger(__name__)

ASK_USER_TOOL = "ask_user_question"

MAX_QUESTIONS = 4
MAX_OPTIONS = 4

# 没有交互通道时的兜底：措辞必须是「指令」，否则模型会重试同一个工具。
HEADLESS_FALLBACK = (
    "本次运行没有可回答的用户。不要再调用 ask_user_question："
    "选择最合理的默认值，在回复里明确说明你假设了什么，然后继续。"
)

_OPTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "minLength": 1, "maxLength": 40},
        "description": {"type": "string", "maxLength": 200},
    },
    "required": ["label"],
    "additionalProperties": False,
}

ASK_USER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_QUESTIONS,
            "description": "把需要用户决定的事一次性问完，不要连环追问。",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "minLength": 1, "maxLength": 500},
                    "header": {"type": "string", "maxLength": 24},
                    "options": {
                        "type": "array",
                        "maxItems": MAX_OPTIONS,
                        "items": _OPTION_SCHEMA,
                        "description": "2-4 个互斥选项，推荐项放第一个；开放式问题留空。",
                    },
                    "multi_select": {"type": "boolean", "default": False},
                },
                "required": ["question"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["questions"],
    "additionalProperties": False,
}

ASK_USER_DESCRIPTION = (
    "在真正的决策岔路口请用户做选择，然后等待回答再继续。"
    "只用在「答案无法从工作区或其它工具得到、猜错会浪费大量工作」的场合；"
    "能自己查到的信息不要问，寒暄与进度确认也不要问。"
)


def run_ask_user(arguments: dict[str, Any]) -> dict[str, Any]:
    """没有交互通道时的兜底实现（正常路径由审批端点回灌答案）。"""
    del arguments
    return {"status": "unanswered", "hint": HEADLESS_FALLBACK}


def ensure_ask_user_tool(db: Session) -> list[str]:
    """注册 ``ask_user_question``；已存在就不动。

    ``requires_approval=True`` 是这套设计的核心：每次调用都必须经过一次
    人工暂停，否则「提问」就退化成模型自问自答。
    """
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == ASK_USER_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=ASK_USER_TOOL,
            description=ASK_USER_DESCRIPTION,
            input_schema=ASK_USER_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=False,
            requires_approval=True,
            timeout_seconds=10.0,
        )
    )
    db.flush()
    logger.info("已注册内置工具", extra={"fields": {"tools": [ASK_USER_TOOL]}})
    return [ASK_USER_TOOL]
