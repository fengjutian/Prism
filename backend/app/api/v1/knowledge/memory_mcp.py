"""记忆的 MCP 传输：让 Claude Code / Cursor / DSH 这类终端共享同一份长期记忆。

和 `agents/mcp_gateway.py` 同一套形态：**无状态 JSON-RPC over HTTP**，Bearer 鉴权，
拒绝带 Origin 的请求（防浏览器 DNS rebinding）。工具作用域是**租户级命名空间**，
所以多个终端看到的是同一份记忆，而不是各自 Agent 的私有空间。

工具：``memory_search`` / ``memory_get`` / ``memory_save``。
写操作要求 ``write:agents``，只读凭据只能读。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.db.session import get_db
from app.services.memory_store.library import LibraryStore

router = APIRouter(prefix="/api/v1", tags=["memory"], dependencies=[])

PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}

_TOOLS: list[dict[str, Any]] = [
    {
        "name": "memory_search",
        "description": "在共享长期记忆里检索事实、偏好与结论",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_get",
        "description": "按 id 读取一条记忆的完整内容与来源证据",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "minLength": 1}},
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_save",
        "description": "把一条值得跨会话记住的事实写入共享记忆",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "minLength": 1, "maxLength": 1000},
                "tags": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 40},
                    "maxItems": 10,
                    "default": [],
                },
            },
            "required": ["content"],
            "additionalProperties": False,
        },
    },
]


def _text(value: str, *, error: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {"content": [{"type": "text", "text": value}]}
    if error:
        payload["isError"] = True
    return payload


async def _call_tool(name: str, arguments: dict[str, Any], *, principal: Principal, db: Session) -> dict[str, Any]:
    store = LibraryStore(db, principal.tenant_id)

    if name == "memory_search":
        query = str(arguments.get("query") or "").strip()
        if not query:
            return _text("query 不能为空", error=True)
        limit = int(arguments.get("limit") or 8)
        items, total = store.list_memories(query=query, limit=limit, shared_only=True)
        lines = [f"共 {total} 条，返回 {len(items)} 条："]
        lines += [f"- [{item.id}] {item.content}" for item in items]
        return _text("\n".join(lines))

    if name == "memory_get":
        detail = store.detail(str(arguments.get("id") or ""), shared_only=True)
        if detail is None:
            return _text("没有这条记忆", error=True)
        evidence = "\n".join(f"> {event['content']}" for event in detail["evidence"])
        return _text(f"{detail['content']}\n\n来源原话：{detail['quote'] or '—'}\n{evidence}".strip())

    if name == "memory_save":
        if "write:agents" not in principal.permissions:
            return _text("当前凭据是只读的，不能写记忆", error=True)
        content = str(arguments.get("content") or "").strip()
        if not content:
            return _text("content 不能为空", error=True)
        tags = [str(tag)[:40] for tag in (arguments.get("tags") or [])][:10]
        item = await store.asave(content, tags=tags)
        db.commit()
        return _text(f"已记住：[{item.id}] {item.content}")

    return _text(f"未知工具：{name}", error=True)


@router.post("/mcp/memory")
async def memory_mcp(
    body: dict,
    request: Request,
    principal: Principal = Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    if request.headers.get("origin") or principal.is_anonymous:
        return Response(status_code=403)

    envelope: dict[str, Any] = {"jsonrpc": "2.0", "id": body.get("id")}
    method = body.get("method")
    params = body.get("params", {})
    if body.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return {**envelope, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in body:
        return Response(status_code=202)
    if not isinstance(params, dict):
        return {**envelope, "error": {"code": -32602, "message": "Invalid params"}}

    if method == "initialize":
        version = params.get("protocolVersion")
        result: dict[str, Any] = {
            "protocolVersion": version if isinstance(version, str) and version in PROTOCOLS else "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "prism-memory", "version": "1.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": _TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return {**envelope, "error": {"code": -32602, "message": "Invalid params"}}
        try:
            result = await _call_tool(name, arguments, principal=principal, db=db)
        except AppError as exc:
            if exc.code == ErrorCode.GUARDRAIL_BLOCKED:
                db.commit()
            result = _text(exc.message, error=True)
    else:
        return {**envelope, "error": {"code": -32601, "message": "Method not found"}}

    return {**envelope, "result": result}
