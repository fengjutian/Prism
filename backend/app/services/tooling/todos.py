"""内置工具 ``write_todos``：让模型把计划外化成清单。

移植自 deepagents 的同名工具（octop-harness 通过 agent 状态维护它）。差别在于
**我们没有会话级待办表**：v1 只做「校验 + 规范化 + 回显」，待办本身靠工具结果
留在上下文里，模型下一轮能看见自己上一次写的清单。

为什么仍然值得有：长任务（复刻网站、跨文件重构）失败的主要形态不是不会做，
而是**做着做着丢了主线**。要求模型把计划写成结构化清单，并在状态变化时再调一次，
比让它把计划散落在正文里可靠得多。

上限是刻意的：一个任务超过 20 条待办，说明拆分粒度错了，应该合并——这条规则
写在 hint 里，比在 schema 里静默拒绝更有用。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition

logger = logging.getLogger(__name__)

TODO_TOOL = "write_todos"

MAX_TODOS = 20
MAX_CONTENT_CHARS = 200
STATUSES = ("pending", "in_progress", "completed")

TODO_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "todos": {
            "type": "array",
            "maxItems": MAX_TODOS,
            "description": "完整清单（覆盖上一次），最多 20 条；不要只传变化的那几条。",
            "items": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_CONTENT_CHARS,
                        "description": "一条可执行的动作，不要写成主题词",
                    },
                    "status": {
                        "type": "string",
                        "enum": list(STATUSES),
                        "default": "pending",
                    },
                },
                "required": ["content"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["todos"],
    "additionalProperties": False,
}

TODO_DESCRIPTION = (
    "维护任务待办清单：传入完整清单（不是增量），返回各状态计数。"
    "开始多步任务时先写一次，每完成一步再写一次；同一时间只保留一个 in_progress。"
)


def run_write_todos(arguments: dict[str, Any]) -> dict[str, Any]:
    raw = arguments.get("todos") or []
    if not isinstance(raw, list):
        raw = []

    todos: list[dict[str, str]] = []
    for item in raw[:MAX_TODOS]:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        status = str(item.get("status") or "pending")
        if status not in STATUSES:
            status = "pending"
        todos.append({"content": content[:MAX_CONTENT_CHARS], "status": status})

    counts = {status: sum(1 for todo in todos if todo["status"] == status) for status in STATUSES}
    if not todos:
        hint = "清单是空的。多步任务先写清单；单步任务不需要调用这个工具。"
    elif counts["pending"] == 0 and counts["in_progress"] == 0:
        hint = "全部完成。进入验证与交付，不要继续新增待办。"
    elif counts["in_progress"] > 1:
        hint = "同时有多个 in_progress：把它们收敛到一个，其余的改回 pending。"
    else:
        hint = "下一步只做 in_progress 那一条；完成后改 completed 并推进下一条。"
    if len(raw) > MAX_TODOS:
        hint += f" 超过 {MAX_TODOS} 条的待办已被丢弃：说明拆分过细，请合并。"

    return {"todos": todos, "counts": counts, "hint": hint}


def ensure_todo_tool(db: Session) -> list[str]:
    """注册 ``write_todos``；已存在就不动。"""
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == TODO_TOOL)):
        return []
    db.add(
        ToolDefinition(
            name=TODO_TOOL,
            description=TODO_DESCRIPTION,
            input_schema=TODO_SCHEMA,
            execution_type="builtin",
            enabled=True,
            read_only=False,
            timeout_seconds=10.0,
        )
    )
    db.flush()
    logger.info("已注册内置工具", extra={"fields": {"tools": [TODO_TOOL]}})
    return [TODO_TOOL]
