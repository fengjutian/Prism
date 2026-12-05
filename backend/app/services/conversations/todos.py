"""会话级待办：`write_todos` 的持久化与注入。

## 为什么放会话而不是 Run

长任务很少只跑一次运行：审批续跑、用户追问、上下文压缩都会开新的 run。
计划挂在 Run 上，续跑时就得从历史消息里把它捞回来——而历史正好是最先被裁掉
的那部分。挂在 Conversation 上，它天然跨运行、跨压缩，并且可以每轮注入。

## 注入是**唯一**的恢复手段

工具结果只在当时那一轮进上下文；一旦被裁掉，模型就再也「看不见」自己的计划。
所以每轮构建 system prompt 时把当前清单渲染成一小段文本注入——这也解释了
为什么这里要限制条数与单条长度：它每一轮都要花 token。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.entities import Conversation

MAX_TODOS = 20
MAX_CONTENT_CHARS = 200
STATUSES = ("pending", "in_progress", "completed")

_STATUS_LABEL = {"pending": "待办", "in_progress": "进行中", "completed": "已完成"}


def normalize_todos(raw: Any) -> list[dict[str, str]]:
    """校验并规范化清单；非法状态一律回落 ``pending``。"""
    if not isinstance(raw, list):
        return []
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
    return todos


def read_todos(db: Session, conversation_id: str) -> list[dict[str, str]]:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        return []
    return normalize_todos(conversation.todos)


def write_todos(db: Session, conversation_id: str, todos: list[dict[str, str]]) -> None:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        return
    conversation.todos = todos
    db.flush()


def todos_block(todos: list[dict[str, str]]) -> str:
    """把清单渲染成注入 system prompt 的文本；空清单不注入。"""
    if not todos:
        return ""
    lines = ["## 当前待办", ""]
    for index, todo in enumerate(todos, start=1):
        label = _STATUS_LABEL.get(todo["status"], "待办")
        lines.append(f"{index}. [{label}] {todo['content']}")
    lines.extend(
        [
            "",
            "用 write_todos 更新完整清单（不是增量）；同一时间只保留一个「进行中」。",
        ]
    )
    return "\n".join(lines)
