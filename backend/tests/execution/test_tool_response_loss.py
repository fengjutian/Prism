import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import AuditLog, ToolDefinition, ToolInvocation, ToolReceipt
from app.services.tooling.core import gateway


@pytest.fixture
def writable_tool(allow_echo):
    # Keep the fixture's schema and policy, but exercise real external-tool classification.
    with SessionLocal() as db:
        tool = db.scalar(select(ToolDefinition).where(ToolDefinition.name == "echo"))
        tool.execution_type = "mcp"
        tool.read_only = False
        tool.config = {"server": "test", "tool": "create_ticket"}
        db.commit()


def invoke(agent, **kwargs):
    with SessionLocal() as db:
        return asyncio.run(
            gateway.ToolGateway(db).invoke(
                run_id="run-response-loss",
                agent_id=agent["id"],
                tool_name="echo",
                arguments={"text": "ticket"},
                **kwargs,
            )
        )


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (TimeoutError(), ErrorCode.TOOL_TIMEOUT),
        (httpx.ReadTimeout("private transport details"), ErrorCode.TOOL_TIMEOUT),
        (httpx.RemoteProtocolError("lost response"), ErrorCode.TOOL_EXECUTION_FAILED),
        (ConnectionResetError(), ErrorCode.TOOL_EXECUTION_FAILED),
        (AppError(ErrorCode.TOOL_TIMEOUT, "timeout", status_code=504), ErrorCode.TOOL_TIMEOUT),
    ],
)
def test_lost_response_blocks_duplicate_and_preserves_evidence(agent, writable_tool, monkeypatch, failure, code):
    writes = []

    async def write_then_disconnect(tool, arguments, **kwargs):
        writes.append(arguments["text"])
        raise failure

    monkeypatch.setattr(gateway, "execute_tool", write_then_disconnect)
    first = invoke(agent)
    assert first.status == "failed" and first.error_code == code
    assert "private" not in first.error_message
    assert invoke(agent).error_code == ErrorCode.CONFLICT
    with pytest.raises(AppError) as replay:
        invoke(agent, invocation_id=first.invocation_id, approved=True)
    assert replay.value.code == ErrorCode.CONFLICT
    assert writes == ["ticket"]
    with SessionLocal() as db:
        original = db.get(ToolInvocation, first.invocation_id)
        assert original.status == "failed" and original.finished_at and original.error_code == code
        assert db.scalar(select(ToolReceipt).where(ToolReceipt.invocation_id == original.id))
        audit = db.scalar(select(AuditLog).where(AuditLog.action == "tool.execute.failed"))
        assert audit.detail["outcome_uncertain"] and audit.detail["invocation_id"] == original.id


def test_duplicate_success_reuses_result(agent, writable_tool, monkeypatch):
    execute = AsyncMock(return_value={"ticket": 42})
    monkeypatch.setattr(gateway, "execute_tool", execute)
    assert invoke(agent).result == invoke(agent).result == {"ticket": 42}
    execute.assert_awaited_once()


def test_read_timeout_allows_new_attempt(agent, allow_echo, monkeypatch):
    execute = AsyncMock(side_effect=[TimeoutError(), {"text": "ok"}])
    monkeypatch.setattr(gateway, "execute_tool", execute)
    assert invoke(agent).error_code == ErrorCode.TOOL_TIMEOUT
    assert invoke(agent).result == {"text": "ok"}
    assert execute.await_count == 2
