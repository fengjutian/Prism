"""内置工具 ``write_todos``：让模型把计划外化成清单。

移植自 deepagents 的同名工具（octop-harness 通过 agent 状态维护它）。
我们的做法是**落到会话上**（`conversations.todos`），并在每轮构建 system prompt
时注入——见 `services/conversations/todos.py`。

为什么值得有：长任务失败的主要形态不是不会做，而是**做着做着丢了主线**。
把计划写成结构化清单、每轮重新注入，比让模型从被裁剪过的历史里回忆可靠得多。

上限是刻意的：一个任务超过 20 条待办，说明拆分粒度错了，应该合并——这条规则
写进 hint 里，比在 schema 里静默拒绝更有用。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition
from app.services.conversations.todos import (
    MAX_CONTENT_CHARS,
    MAX_TODOS,
    STATUSES,
    normalize_todos,
    write_todos,
)

logger = logging.getLogger(__name__)

TODO_TOOL = "write_todos"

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
    "清单会跨轮保留并在下一轮自动注入，不要重复粘贴整份清单。"
)


def run_write_todos(
    arguments: dict[str, Any],
    *,
    db: Session | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    raw = arguments.get("todos") or []
    todos = normalize_todos(raw)

    persisted = False
    if db is not None and conversation_id:
        write_todos(db, conversation_id, todos)
        db.commit()
        persisted = True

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
    if not persisted:
        # 定时任务 / 子运行里没有会话可写：明确告诉模型「这一份不会跨轮保留」，
        # 免得它以为下一轮还记得。
        hint += " 本次运行没有可写入的会话，清单不会跨轮保留。"

    return {"todos": todos, "counts": counts, "persisted": persisted, "hint": hint}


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
