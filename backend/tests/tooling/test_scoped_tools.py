import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent
from app.services.agents.runtime import agent_runtime
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.tooling.builtin import scoped


def configure(monkeypatch, aid, name, spec):
    monkeypatch.setenv("PRISM_TOOL_SCOPES", json.dumps({aid: {name: {"test": spec}}}))
    return {"operation": next(iter(scoped.operations(aid, name)))}


def allow(client, aid, name):
    response = client.post("/api/v1/policy-rules", json={"agent_id": aid, "tool_name": name, "effect": "allow"})
    assert response.status_code == 201


@pytest.fixture
def aid(agent):
    with SessionLocal() as db:
        scoped.register(db)
        scoped.register(db)
        db.get(Agent, agent["id"]).directory_guard_enabled = True
        db.commit()
    return agent["id"]


def test_only_specific_grants_can_offer_operations(client, aid, monkeypatch, tmp_path):
    name = scoped.PRIVATE
    monkeypatch.delenv("PRISM_TOOL_SCOPES", raising=False)

    def tools():
        with SessionLocal() as db:
            return {
                s["function"]["name"]: s["function"] for s in available_tool_specs(db, agent=db.get(Agent, aid))
            }

    assert not scoped.TOOLS.keys() & tools().keys()
    old = configure(monkeypatch, aid, name, {"file": str(tmp_path / "first")})
    allow(client, aid, "*")
    assert name not in tools()
    allow(client, aid, name)
    spec = tools()[name]
    assert spec["parameters"]["properties"]["operation"]["enum"] == [old["operation"]]
    assert str(tmp_path) not in str(spec)
    assert scoped.operations("other", name) == {}
    configure(monkeypatch, aid, name, {"file": str(tmp_path / "second")})
    with pytest.raises(AppError):
        scoped.resolve(aid, name, old)
    monkeypatch.setenv("PRISM_TOOL_SCOPES", "invalid")
    assert name not in tools()


def test_file_scopes(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    text = root / "note.txt"
    text.write_text("before")
    args = configure(monkeypatch, "a", scoped.EXTERNAL, {"root": str(root), "access": "read"})
    args["path"] = "note.txt"
    assert asyncio.run(scoped.execute("a", scoped.EXTERNAL, args)) == {"text": "before"}
    for change in ({"path": "../outside"}, {"path": "C:/test"}, {"text": "write"}, {"path": "/etc/hosts"}):
        with pytest.raises(AppError):
            asyncio.run(scoped.execute("a", scoped.EXTERNAL, {**args, **change}))
    link = root / "link"
    link.hardlink_to(text)
    with pytest.raises(AppError):
        asyncio.run(scoped.execute("a", scoped.EXTERNAL, args))
    link.unlink()
    args = configure(monkeypatch, "a", scoped.PRIVATE, {"file": str(text)})
    assert asyncio.run(scoped.execute("a", scoped.PRIVATE, args)) == {"text": "before"}
    with pytest.raises(AppError):
        asyncio.run(scoped.execute("a", scoped.PRIVATE, {**args, "path": "other"}))


@pytest.mark.parametrize("name", ["host.exec", "service.manage", "package.install", "system.config"])
def test_fixed_command_only(name, tmp_path, monkeypatch):
    spec = {"argv": [str(Path(sys.executable).resolve()), "--version"], "cwd": str(tmp_path)}
    args = configure(monkeypatch, "a", name, spec)
    with pytest.raises(AppError):
        asyncio.run(scoped.execute("a", name, {**args, "command": "extra"}))
    result = asyncio.run(scoped.execute("a", name, args))
    assert result["exit_code"] == 0 and "Python" in result["output"]


def test_network_uses_existing_egress_controls(monkeypatch):
    monkeypatch.setattr(settings, "web_fetch_enabled", True)
    fetch = AsyncMock(return_value={"text": "ok"})
    monkeypatch.setattr(scoped, "run_web_tool", fetch)
    spec = {"url": "https://example.com/docs"}
    args = configure(monkeypatch, "a", scoped.NETWORK, spec)
    asyncio.run(scoped.execute("a", scoped.NETWORK, args))
    fetch.assert_awaited_once_with("web_fetch", spec)
    monkeypatch.setattr(settings, "web_fetch_enabled", False)
    with pytest.raises(AppError):
        asyncio.run(scoped.execute("a", scoped.NETWORK, args))


class Provider(ModelProvider):
    def __init__(self, args):
        self.replies = [
            ModelReply(text="", tool_calls=(ToolCall(id="c", name=scoped.EXTERNAL, arguments=args),)),
            ModelReply(text="done"),
        ]

    async def generate(self, *, model, messages, tools=None):
        return self.replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


@pytest.mark.parametrize("revoke", [False, True])
def test_approval_revalidates_before_writing(client, aid, conversation, monkeypatch, tmp_path, revoke):
    path = tmp_path / "demo.txt"
    path.write_text("before")
    args = configure(monkeypatch, aid, scoped.EXTERNAL, {"root": str(tmp_path), "access": "edit"})
    allow(client, aid, scoped.EXTERNAL)
    provider = Provider({**args, "path": "demo.txt", "text": "after"})
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "update file"})
    assert response.status_code == 202, response.text
    assert path.read_text() == "before"
    if revoke:
        monkeypatch.delenv("PRISM_TOOL_SCOPES")
    approved = client.post(f"/api/v1/approvals/{response.json()['approval_id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    assert path.read_text() == ("before" if revoke else "after")
