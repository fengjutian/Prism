"""模型可见的记忆工具：``memory_search`` / ``memory_save``。

自动注入只解决「该记的能进上下文」；这两个工具补另一半：模型可以主动查、主动记。
和知识库工具一样，执行走网关分支（需要 db 与 agent_id），不是进程内匿名函数。

两者都是平台内建能力，默认放行（``DEFAULT_ALLOWED_TOOLS``）：
读写范围被 ``LibraryStore`` 锁在「当前 Agent 的命名空间 + 租户共享」，不碰文件系统，
写操作记 ``memory.tool.save`` 审计。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Agent, ToolDefinition
from app.services.audit.service import AuditService
from app.services.memory_store.library import LibraryStore

logger = logging.getLogger(__name__)

MEMORY_SEARCH_TOOL = "memory_search"
MEMORY_SAVE_TOOL = "memory_save"
MEMORY_GET_TOOL = "memory_get"
MEMORY_TOOL_NAMES = frozenset({MEMORY_SEARCH_TOOL, MEMORY_SAVE_TOOL, MEMORY_GET_TOOL})

_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "要查的关键词或一句话"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
    },
    "required": ["query"],
    "additionalProperties": False,
}

_GET_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "minLength": 1, "maxLength": 64, "description": "memory_search 返回的 id"},
    },
    "required": ["id"],
    "additionalProperties": False,
}

_SAVE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "content": {"type": "string", "minLength": 1, "maxLength": 1000, "description": "值得长期记住的一句话"},
        "tags": {
            "type": "array",
            "items": {"type": "string", "maxLength": 40},
            "maxItems": 10,
            "default": [],
        },
    },
    "required": ["content"],
    "additionalProperties": False,
}


def _iso(value: Any) -> str | None:
    """工具结果要能 json.dumps（落库 + 旁路），datetime 一律转 ISO 字符串。"""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def ensure_memory_tools(db: Session) -> None:
    """在当前租户注册记忆工具；已存在就不动（管理员停用后不被重新建回来）。"""
    definitions = (
        (MEMORY_SEARCH_TOOL, "在长期记忆里检索与问题相关的事实", _SEARCH_SCHEMA, True),
        (MEMORY_GET_TOOL, "按 id 读取一条记忆的完整内容与来源证据", _GET_SCHEMA, True),
        (MEMORY_SAVE_TOOL, "把一条值得跨会话记住的事实写入长期记忆", _SAVE_SCHEMA, False),
    )
    for name, description, schema, read_only in definitions:
        if db.scalar(select(ToolDefinition).where(ToolDefinition.name == name)) is not None:
            continue
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=schema,
                execution_type="builtin",
                enabled=True,
                read_only=read_only,
                timeout_seconds=15.0,
            )
        )
    db.flush()


async def run_memory_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    db: Session,
    agent_id: str | None,
) -> dict[str, Any]:
    if agent_id is None:
        raise AppError(ErrorCode.POLICY_DENIED, "记忆工具必须由 Agent 调用", status_code=403)
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(ErrorCode.NOT_FOUND, "Agent not found", status_code=404)
    store = LibraryStore(db, agent.tenant_id)

    if tool_name == MEMORY_SEARCH_TOOL:
        query = str(arguments.get("query") or "").strip()
        if not query:
            raise AppError(ErrorCode.VALIDATION_ERROR, "query 不能为空", status_code=422)
        limit = int(arguments.get("limit") or 8)
        items, _ = store.list(agent_id=agent_id, query=query, limit=limit)
        result: dict[str, Any] = {
            "count": len(items),
            "items": [
                {"id": item.id, "content": item.content, "tags": list(item.tags)}
                for item in items
            ],
        }
        # 0 命中是最容易被模型误读成「再搜一次就有了」的结果：
        # 它会在同一通道反复重试，把轮次烧光。把「换通道」写进结果里，
        # 比指望模型自己意识到更可靠。
        result["hint"] = (
            "记忆里没有命中。不要重复同一查询：改用 knowledge_search 查知识库，"
            "再用 web_search / web_fetch 查公网；仍然没有就向用户说明缺什么。"
            if not items
            else "这些是跨会话的历史记忆，与本轮问题无关时直接忽略。"
        )
        return result

    if tool_name == MEMORY_GET_TOOL:
        memory_id = str(arguments.get("id") or "").strip()
        if not memory_id:
            raise AppError(ErrorCode.VALIDATION_ERROR, "id 不能为空", status_code=422)
        detail = store.detail(memory_id)
        if detail is None:
            return {
                "error": "未找到这条记忆",
                "hint": "id 可能已被删除或不属于当前 Agent；重新 memory_search 一次，不要重复同一 id。",
            }
        evidence = [
            {
                "content": str(event.get("content") or "")[:400],
                "event_type": event.get("event_type"),
            }
            for event in (detail.get("evidence") or [])[:3]
        ]
        return {
            "id": detail["id"],
            "content": detail["content"],
            "quote": detail.get("quote"),
            "confidence": detail.get("confidence"),
            "tags": list(detail.get("tags") or []),
            "created_at": _iso(detail.get("created_at")),
            "evidence": evidence,
            "hint": "这是记忆原文与来源。它来自历史会话，可能已经过时；作为事实引用前先确认。",
        }

    if tool_name == MEMORY_SAVE_TOOL:
        content = str(arguments.get("content") or "").strip()
        if not content:
            raise AppError(ErrorCode.VALIDATION_ERROR, "content 不能为空", status_code=422)
        tags = [str(tag)[:40] for tag in (arguments.get("tags") or [])][:10]
        item = store.save(content, agent_id=agent_id, tags=tags)
        AuditService(db).record(
            action="memory.tool.save",
            actor=f"agent:{agent_id}",
            resource=f"memory:{item.id}",
            decision="allow",
            reason="Agent 通过 memory_save 写入记忆",
            detail={"agent_id": agent_id, "tags": tags},
        )
        db.commit()
        return {"id": item.id, "content": item.content}

    raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, f"未知记忆工具：{tool_name}", status_code=500)
