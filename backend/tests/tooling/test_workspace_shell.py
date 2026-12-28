import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolDefinition
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.artifacts.service import ArtifactStore
from app.services.execution.executor_client import ExecutorClient, ExecutorRun
from app.services.governance.policy import PolicyEngine
from app.services.skills_catalog.builtin_skills import ensure_shell_exec_tool
from app.services.tooling.core.executor import execute_tool
from app.services.tooling.workspace import shell
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.fixture
def project(tmp_path, monkeypatch, agent):
    root = tmp_path / "project"
    root.mkdir()
    config = tmp_path / "grant.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    with SessionLocal() as db:
        row = db.get(Agent, agent["id"])
        row.local_directory_access = "edit"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        db.commit()
    return root


def test_shell_settings(client, agent, project, monkeypatch):
    aid = agent["id"]
    url = f"/api/v1/agents/{aid}/shell-settings"
    payload = {"mode": "workspace", "runtime": "node"}
    assert client.put(url, json={**payload, "path": "/"}).status_code == 422
    assert client.put(url, json=payload).status_code == 200
    tool = ToolDefinition(
        name="shell.exec", execution_type="executor", read_only=False, config={"runtime": "shell"}
    )
    with SessionLocal() as db:
        engine = PolicyEngine(db)
        assert not engine.evaluate_tool(agent_id=aid, tool=tool).allowed
        response = client.post(
            "/api/v1/policy-rules", json={"agent_id": aid, "tool_name": "shell.exec", "effect": "allow"}
        )
        assert response.status_code == 201
        assert engine.evaluate_tool(agent_id=aid, tool=tool).allowed
        monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
        assert not engine.evaluate_tool(agent_id=aid, tool=tool).allowed
        monkeypatch.setattr(settings, "executor_network_mode", "none")
        db.get(Agent, aid).local_directory_access = "read"
        db.commit()
        assert not engine.evaluate_tool(agent_id=aid, tool=tool).allowed
    assert client.put(url, json=payload).status_code == 403
    assert client.put(url, json={**payload, "mode": "disabled"}).status_code == 200
    with SessionLocal() as db:
        assert not PolicyEngine(db).evaluate_tool(agent_id=aid, tool=tool).allowed


@pytest.mark.parametrize("status", ["succeeded", "timeout"])
def test_workspace_survives_execution(client, agent, project, monkeypatch, status):
    aid = agent["id"]
    response = client.put(f"/api/v1/agents/{aid}/shell-settings", json={"mode": "workspace", "runtime": "node"})
    assert response.status_code == 200
    marker = project / "keep.txt"
    marker.write_text("original")
    run = AsyncMock(return_value=ExecutorRun(status, 0, "ok", "", False, False, False, False, 5, [], project))
    monkeypatch.setattr(ExecutorClient, "run", run)
    tool = ToolDefinition(
        name="shell.exec", execution_type="executor", read_only=False, config={"runtime": "shell"}
    )
    with SessionLocal() as db:
        task = execute_tool(tool, {"command": "npm test"}, agent_id=aid, artifact_store=ArtifactStore(db))
        if status == "timeout":
            with pytest.raises(AppError):
                asyncio.run(task)
        else:
            assert asyncio.run(task)["stdout"] == "ok"
    assert marker.read_text() == "original"
    args = run.await_args.kwargs
    assert args["workspace_dir"] == project
    assert args["require_offline"] and not args["inputs"]
    assert args["image"] == settings.executor_node_image


def test_reject_alias_and_changed_root(project, agent):
    grant = local_directory_grant_key(agent["id"])
    outside = project.parent / "private"
    outside.write_text("outside")
    link = project / "alias"
    link.hardlink_to(outside)
    with pytest.raises(AppError):
        shell.checked_root(grant)
    link.unlink()
    project.rename(project.parent / "old")
    project.mkdir()
    with pytest.raises(AppError):
        shell.checked_root(grant)


def test_shell_gateway_and_model_visibility(client, agent, project, monkeypatch):
    aid = agent["id"]
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "fake_executor.py"
    monkeypatch.setattr(
        settings, "executor_command", f'"{Path(sys.executable).as_posix()}" "{fixture.as_posix()}"'
    )
    monkeypatch.setenv("FAKE_EXECUTOR_MODE", "success")
    with SessionLocal() as db:
        ensure_shell_exec_tool(db)
        db.commit()
    base = f"/api/v1/agents/{aid}"
    payload = {"mode": "workspace", "runtime": "node"}
    assert client.put(f"{base}/shell-settings", json=payload).status_code == 200
    rule = {"agent_id": aid, "tool_name": "shell.exec", "effect": "allow"}
    assert client.post("/api/v1/policy-rules", json=rule).status_code == 201
    with SessionLocal() as db:
        specs = available_tool_specs(db, agent=db.get(Agent, aid))
        spec = next(s["function"] for s in specs if s["function"]["name"] == "shell.exec")
        assert "/workspace" in spec["description"]
    url = f"{base}/tools/shell.exec/invoke"
    args = {"arguments": {"command": "npm test"}}
    response = client.post(url, json=args)
    assert response.status_code == 200, response.text
    assert response.json()["allowed"] and not response.json()["artifacts"]
    assert (project / "output" / "report.txt").read_bytes() == b"hello artifact"
    assert client.put(f"{base}/shell-settings", json={**payload, "mode": "disabled"}).status_code == 200
    with SessionLocal() as db:
        specs = available_tool_specs(db, agent=db.get(Agent, aid))
        assert all(s["function"]["name"] != "shell.exec" for s in specs)
    denied = client.post(url, json=args).json()
    assert denied["allowed"] is False and denied["result"] is None
