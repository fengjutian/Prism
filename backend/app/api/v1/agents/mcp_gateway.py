"""Stateless MCP transport for explicitly published agents."""

from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.helpers import get_or_404
from app.api.v1.agents.conversations import create_conversation
from app.api.v1.conversations.messages import send_message
from app.core.errors import AppError
from app.core.security import WRITE_AGENTS, Principal
from app.db.session import get_db
from app.models.entities import Agent
from app.schemas.dto import ConversationCreate, MessageCreate, SendMessageResponse
from app.services.governance import abac

router = APIRouter(prefix="/api/v1", tags=["agent-mcp"])
PROTOCOLS = {"2025-03-26", "2025-06-18", "2025-11-25"}


class McpPublication(BaseModel):
    enabled: bool


@router.get("/agents/{agent_id}/mcp", response_model=McpPublication)
def get_publication(
    agent_id: str,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    return McpPublication(enabled=agent.mcp_enabled)


async def _call_agent(agent: Agent, payload: MessageCreate, principal: Principal, db: Session):
    conversation = create_conversation(agent.id, ConversationCreate(title="MCP"), principal=principal, db=db)
    return await send_message(conversation.id, payload, Response(), principal=principal, db=db)


@router.post("/agents/{agent_id}/mcp/test")
async def test_publication(
    agent_id: str,
    payload: MessageCreate,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    if not agent.mcp_enabled:
        return Response(status_code=409)
    return await _call_agent(agent, MessageCreate(content=payload.content, mode="ask"), principal, db)


@router.put("/agents/{agent_id}/mcp")
def publish_agent(
    agent_id: str,
    payload: McpPublication,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    agent = get_or_404(db, Agent, agent_id, "Agent")
    abac.enforce(db, principal, action="write", resource_type="agent", resource=agent)
    agent.mcp_enabled = payload.enabled
    db.commit()
    return payload


@router.post("/mcp/agents")
async def agent_mcp(
    body: dict,
    request: Request,
    principal: Principal = Depends(require_permission(WRITE_AGENTS)),
    db: Session = Depends(get_db),
):
    if request.headers.get("origin") or principal.is_anonymous:
        return Response(status_code=403)
    envelope = {"jsonrpc": "2.0", "id": body.get("id")}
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
            "serverInfo": {"name": "open-agent-os", "version": "1.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        agents = db.scalars(
            select(Agent)
            .where(
                Agent.tenant_id == principal.tenant_id,
                Agent.mcp_enabled.is_(True),
            )
            .order_by(Agent.id)
        )
        result = {
            "tools": [
                {
                    "name": f"agent_{agent.id}",
                    "description": agent.description or agent.name,
                    "inputSchema": {
                        "type": "object",
                        "properties": {"prompt": {"type": "string"}},
                        "required": ["prompt"],
                        "additionalProperties": False,
                    },
                }
                for agent in agents
                if abac.decide(db, principal, action="write", resource_type="agent", resource=agent).allowed
            ]
        }
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments")
        agent = db.get(Agent, name[6:]) if isinstance(name, str) and name.startswith("agent_") else None
        if agent is None or agent.tenant_id != principal.tenant_id or not agent.mcp_enabled:
            return {**envelope, "error": {"code": -32602, "message": "Unknown tool"}}
        try:
            payload = MessageCreate.model_validate(
                {
                    "content": arguments.get("prompt") if isinstance(arguments, dict) else None,
                }
            )
            reply = await _call_agent(agent, payload, principal, db)
            if isinstance(reply, SendMessageResponse):
                result = {"content": [{"type": "text", "text": reply.assistant_message.content}]}
            else:
                result = {"content": [{"type": "text", "text": reply.model_dump_json()}], "isError": True}
        except (ValidationError, AppError):
            result = {"content": [{"type": "text", "text": "Agent call failed"}], "isError": True}
    else:
        return {**envelope, "error": {"code": -32601, "message": "Method not found"}}
    return {**envelope, "result": result}
