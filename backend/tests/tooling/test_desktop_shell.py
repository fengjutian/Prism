"""Run real desktop supervisor tests after cargo build --bin prism-shell."""

import asyncio
import os
import shutil
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolApproval
from app.services.agents.runtime import agent_runtime
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.skills_catalog.builtin_skills import ensure_shell_exec_tool
from app.services.tooling.workspace import desktop_shell, shell
from app.services.tooling.workspace.local_directory import local_directory_grant_key

BINARY = (
    Path(__file__).resolve().parents[3]
    / "rust-executor/target/debug"
    / ("prism-shell.exe" if os.name == "nt" else "prism-shell")
)


@pytest.fixture
def project(agent, tmp_path, monkeypatch):
    root = tmp_path / "demo project"
    root.mkdir()
    config = tmp_path / "grant.txt"
    config.write_text(str(root), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(settings, "executor_enabled", False)
    monkeypatch.setattr(settings, "desktop_shell_command", str(BINARY))
    with SessionLocal() as db:
        ensure_shell_exec_tool(db)
        row = db.get(Agent, agent["id"])
        row.local_directory_access = "edit"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        row.directory_guard_enabled = True
        db.commit()
    return root


def select_mode(client, aid, mode):
    return client.put(f"/api/v1/agents/{aid}/shell-settings", json={"mode": mode, "runtime": "node"})


def test_missing_helper_does_not_grant_host_access(client, agent, project, monkeypatch):
    monkeypatch.setattr(settings, "desktop_shell_command", "")
    assert select_mode(client, agent["id"], "local").status_code == 503
    with SessionLocal() as db:
        assert shell.shell_config(db, agent["id"])["mode"] == "isolated"


def test_desktop_shell_configured_defaults_to_native(agent, project):
    with SessionLocal() as db:
        assert shell.shell_config(db, agent["id"])["mode"] == "native"


class Script(ModelProvider):
    def __init__(self):
        call = ToolCall(id="c", name="shell.exec", arguments={"command": "echo approved > proof.txt"})
        self.replies = [ModelReply(text="", tool_calls=(call,)), ModelReply(text="done")]

    async def generate(self, *, model, messages, tools=None):
        return self.replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


@pytest.mark.parametrize("mode", ["local", "native"])
@pytest.mark.parametrize("resave", [False, True])
def test_approval_bound_to_current_mode(client, agent, conversation, project, monkeypatch, mode, resave):
    aid = agent["id"]
    if not desktop_shell.available(mode):
        monkeypatch.setattr(desktop_shell, "available", lambda name: True)
        monkeypatch.setattr(desktop_shell, "probe", AsyncMock())

        async def fake_run(current, command, timeout):
            (Path(current["cwd"]) / "proof.txt").write_text("approved")
            return {"exit_code": 0, "stdout": "ok", "stderr": ""}

        monkeypatch.setattr(desktop_shell, "run_process", fake_run)
    response = select_mode(client, aid, mode)
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        assert all(
            s["function"]["name"] != "shell.exec" for s in available_tool_specs(db, agent=db.get(Agent, aid))
        )
    grant = client.put(f"/api/v1/agents/{aid}/tool-access", json={"effect": "allow", "tools": ["shell.exec"]})
    assert grant.json() == ["shell.exec"], grant.text
    with SessionLocal() as db:
        assert any(
            s["function"]["name"] == "shell.exec" for s in available_tool_specs(db, agent=db.get(Agent, aid))
        )
    script = Script()
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: script)
    result = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "test shell"})
    assert result.status_code == 202, result.text
    approval = result.json()["approval_id"]
    assert not (project / "proof.txt").exists()
    with SessionLocal() as db:
        snapshot = db.get(ToolApproval, approval).arguments[desktop_shell.SNAPSHOT]
        assert snapshot["mode"] == mode and Path(snapshot["cwd"]) == project
    if resave:
        assert select_mode(client, aid, mode).status_code == 200
    done = client.post(f"/api/v1/approvals/{approval}/approve", json={})
    assert done.status_code == 200, done.text
    assert (project / "proof.txt").exists() is not resave, done.text


def test_local_npm_build_requires_approval(client, agent, conversation, project, monkeypatch):
    if not desktop_shell.available("local") or not shutil.which("npm") or not shutil.which("node"):
        pytest.skip("Requires prism-shell and Node.js with npm")
    (project / "package.json").write_text('{"scripts":{"build":"node build.js"}}')
    (project / "build.js").write_text("require('node:fs').writeFileSync('output.txt', 'built')")
    aid = agent["id"]
    assert select_mode(client, aid, "local").status_code == 200
    url = f"/api/v1/agents/{aid}/tool-access"
    assert client.put(url, json={"effect": "allow", "tools": ["shell.exec"]}).status_code == 200
    script = Script()
    script.replies[0].tool_calls[0].arguments["command"] = "npm run build"
    monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: script)
    result = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "build"})
    assert result.status_code == 202, result.text
    assert not (project / "output.txt").exists()
    approval = result.json()["approval_id"]
    done = client.post(f"/api/v1/approvals/{approval}/approve", json={})
    assert done.status_code == 200, done.text
    assert (project / "output.txt").read_text() == "built"


def test_sandbox_rejects_parent_file(project):
    if not desktop_shell.available("native"):
        pytest.skip("native supervisor not built or sandbox unavailable")
    (project.parent / "outside.txt").write_text("private")
    command = r"type ..\outside.txt" if sys.platform == "win32" else "cat ../outside.txt"
    with pytest.raises(AppError) as error:
        asyncio.run(desktop_shell.run_process({"mode": "native", "cwd": str(project)}, command, 4))
    assert "private" not in error.value.message


def test_timeout_and_limits(project, monkeypatch):
    if not desktop_shell.available("local"):
        pytest.skip("supervisor not built")
    context = {"mode": "local", "cwd": str(project)}
    monkeypatch.setattr(settings, "executor_max_output_bytes", 5)
    data = asyncio.run(desktop_shell.run_process(context, "echo abcdef", 3))
    assert data["stdout"] == "abcde" and data["stdout_truncated"]
    wait = "ping -n 6 127.0.0.1" if os.name == "nt" else "sleep 6"
    with pytest.raises(AppError) as error:
        asyncio.run(desktop_shell.run_process(context, wait, 0.2))
    assert error.value.status_code == 504
