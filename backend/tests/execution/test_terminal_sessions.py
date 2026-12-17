"""终端会话（交互式终端）：生命周期、工作区共享、租户隔离与审计。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import settings
from app.services.execution import terminal_sessions
from app.services.execution.executor_client import ExecutorLogLine, ExecutorRun

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731


class _FakeClient:
    """记录每次调用参数，并假装在工作区里写了一个文件。"""

    calls: list[dict] = []

    async def run(self, **kwargs) -> ExecutorRun:
        _FakeClient.calls.append(kwargs)
        on_log = kwargs.get("on_log")
        if on_log is not None:
            on_log(ExecutorLogLine(stream="stdout", text="streamed\n"))
        workspace = kwargs.get("workspace_dir")
        if workspace is not None:
            Path(workspace, "note.txt").write_text("hello", encoding="utf-8")
        return ExecutorRun(
            status="succeeded",
            exit_code=0,
            stdout="file1\nfile2\n",
            stderr="",
            stdout_truncated=False,
            stderr_truncated=False,
            stdout_binary=False,
            stderr_binary=False,
            duration_ms=7,
            artifacts=[],
            workspace_dir=Path(workspace) if workspace is not None else Path("."),
        )


@pytest.fixture(autouse=True)
def sessions_enabled(monkeypatch):
    monkeypatch.setattr(settings, "terminal_sessions_enabled", True)
    monkeypatch.setattr(settings, "terminal_local_enabled", False)
    _FakeClient.calls = []
    terminal_sessions.get_registry().close_all()
    yield
    terminal_sessions.get_registry().close_all()


@pytest.fixture
def fake_executor(monkeypatch):
    monkeypatch.setattr(terminal_sessions, "ExecutorClient", _FakeClient)
    return _FakeClient


def _create(client) -> dict:
    response = client.post("/api/v1/terminal/sessions")
    assert response.status_code == 201, response.text
    return response.json()


def test_sessions_are_off_by_default(client, monkeypatch):
    monkeypatch.setattr(settings, "terminal_sessions_enabled", False)
    assert client.post("/api/v1/terminal/sessions").status_code == 404
    assert client.get("/api/v1/terminal/sessions").status_code == 404


def test_create_list_and_close(client):
    session = _create(client)
    assert session["id"].startswith("term_")
    assert session["cwd"] == ""
    assert session["commands"] == 0
    assert session["status"] == "active"

    listed = client.get("/api/v1/terminal/sessions").json()
    assert [item["id"] for item in listed["sessions"]] == [session["id"]]

    assert client.delete(f"/api/v1/terminal/sessions/{session['id']}").status_code == 204
    assert client.get(f"/api/v1/terminal/sessions/{session['id']}").status_code == 404


def test_close_removes_the_workspace_directory(client):
    session = _create(client)
    workspace = terminal_sessions.get_registry().get("default", session["id"]).workspace_dir
    assert workspace.exists()
    client.delete(f"/api/v1/terminal/sessions/{session['id']}")
    assert not workspace.exists()


def test_exec_runs_in_the_session_workspace(client, fake_executor):
    session = _create(client)
    response = client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls -la"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["command"] == "ls"
    assert body["status"] == "succeeded"
    assert body["stdout"] == "file1\nfile2\n"
    assert body["duration_ms"] == 7
    # 会话执行必须复用会话工作区（而不是每次新建临时目录）。
    call = fake_executor.calls[0]
    assert call["workspace_dir"] is not None
    assert Path(call["workspace_dir"]).exists()
    # 会话当前目录被拼在命令前面（我们自己加的，不是用户原文）。
    assert call["command"].startswith("cd /workspace && ")
    assert call["command"].endswith("ls -la")


def test_stream_exec_session_emits_logs_and_result(client, fake_executor):
    session = _create(client)
    response = client.post(
        f"/api/v1/terminal/sessions/{session['id']}/exec/stream",
        json={"command": "ls"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [chunk for chunk in response.text.split("\n\n") if chunk.strip()]
    assert any("event: log" in event for event in events)
    completed = next(event for event in events if "event: completed" in event)
    data = json.loads(completed.split("data: ", 1)[1])
    assert data["result"]["session_id"] == session["id"]
    assert data["result"]["stdout"] == "file1\nfile2\n"


def test_commands_share_one_workspace(client, fake_executor):
    session = _create(client)
    for _ in range(3):
        client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls"})
    workspaces = {call["workspace_dir"] for call in fake_executor.calls}
    assert len(workspaces) == 1

    detail = client.get(f"/api/v1/terminal/sessions/{session['id']}").json()
    assert detail["commands"] == 3
    assert len(detail["history"]) == 3
    assert detail["history"][0]["command"] == "ls"


def test_cd_changes_the_session_directory(client, fake_executor):
    session = _create(client)
    response = client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "cd sub"})
    assert response.status_code == 422, response.text  # sub 目录还不存在


def test_cd_into_an_existing_directory(client, fake_executor):
    session = _create(client)
    workspace = terminal_sessions.get_registry().get("default", session["id"]).workspace_dir
    (workspace / "sub").mkdir()

    response = client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "cd sub"})
    assert response.status_code == 200, response.text
    assert response.json()["cwd"] == "sub"

    # 后续命令要带上新的工作目录。
    client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls"})
    assert "cd /workspace/sub && " in fake_executor.calls[-1]["command"]


@pytest.mark.parametrize("command", ["cd ..", "cd /etc", "cd /workspace/../.."])
def test_cd_cannot_leave_the_session_workspace(client, fake_executor, command):
    session = _create(client)
    response = client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": command})
    assert response.status_code == 422, command


def test_session_exec_rejects_dangerous_commands(client, fake_executor):
    session = _create(client)
    response = client.post(
        f"/api/v1/terminal/sessions/{session['id']}/exec",
        json={"command": "find . -exec touch pwned +"},
    )
    assert response.status_code == 422
    assert fake_executor.calls == []


def test_audit_trails_for_session_lifecycle(client, fake_executor):
    session = _create(client)
    client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls"})
    client.post(
        f"/api/v1/terminal/sessions/{session['id']}/exec",
        json={"command": "find . -exec touch x +"},
    )
    client.delete(f"/api/v1/terminal/sessions/{session['id']}")

    logs = client.get("/api/v1/audit-logs", params={"action": "terminal.session.create"}).json()
    assert logs["total"] >= 1

    exec_logs = client.get("/api/v1/audit-logs", params={"action": "terminal.session.exec"}).json()
    decisions = [item["decision"] for item in exec_logs["items"]]
    assert "allow" in decisions
    assert "deny" in decisions


def test_audit_is_written_before_the_command_runs(client, monkeypatch):
    """先审计后执行：容器启动之前，allow 审计已经在库里了。"""
    session = _create(client)
    seen: dict = {}

    class _CheckingClient(_FakeClient):
        async def run(self, **kwargs) -> ExecutorRun:
            from sqlalchemy import select

            from app.db.session import SessionLocal
            from app.models.entities import AuditLog

            with SessionLocal() as db:
                rows = db.scalars(select(AuditLog).where(AuditLog.action == "terminal.session.exec")).all()
            seen["decisions"] = [row.decision for row in rows]
            return await _FakeClient.run(self, **kwargs)

    monkeypatch.setattr(terminal_sessions, "ExecutorClient", _CheckingClient)
    response = client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls"})
    assert response.status_code == 200, response.text
    assert seen["decisions"] == ["allow"]


def test_rejected_command_leaves_only_a_deny_trail(client, fake_executor):
    session = _create(client)
    response = client.post(
        f"/api/v1/terminal/sessions/{session['id']}/exec",
        json={"command": "find . -exec touch x +"},
    )
    assert response.status_code == 422
    logs = client.get("/api/v1/audit-logs", params={"action": "terminal.session.exec"}).json()
    assert [item["decision"] for item in logs["items"]] == ["deny"]


def test_sessions_are_isolated_between_tenants(client, tenant_key, fake_executor):
    session = _create(client)
    other = tenant_key("tenant-b", "admin")
    response = client.get(f"/api/v1/terminal/sessions/{session['id']}", headers=H(other))
    assert response.status_code == 404
    listed = client.get("/api/v1/terminal/sessions", headers=H(other)).json()
    assert listed["sessions"] == []


def test_expired_sessions_are_reclaimed(client, fake_executor, monkeypatch):
    session = _create(client)
    stored = terminal_sessions.get_registry().get("default", session["id"])
    # 硬 TTL：把创建时间挪到过去。
    monkeypatch.setattr(stored, "created_at", stored.created_at - 10_000)
    assert client.get(f"/api/v1/terminal/sessions/{session['id']}").status_code == 404


def test_idle_sessions_are_reclaimed(client, fake_executor, monkeypatch):
    session = _create(client)
    stored = terminal_sessions.get_registry().get("default", session["id"])
    monkeypatch.setattr(stored, "last_active_at", stored.last_active_at - 10_000)
    assert client.get(f"/api/v1/terminal/sessions/{session['id']}").status_code == 404


def test_per_tenant_session_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "terminal_session_max_per_tenant", 2)
    _create(client)
    _create(client)
    response = client.post("/api/v1/terminal/sessions")
    assert response.status_code == 409


def test_session_command_limit(client, fake_executor, monkeypatch):
    monkeypatch.setattr(settings, "terminal_session_max_commands", 2)
    session = _create(client)
    for _ in range(2):
        assert (
            client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls"}).status_code
            == 200
        )
    response = client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls"})
    assert response.status_code == 409


def test_session_files_endpoint_lists_the_workspace(client, fake_executor):
    session = _create(client)
    client.post(f"/api/v1/terminal/sessions/{session['id']}/exec", json={"command": "ls"})
    body = client.get(f"/api/v1/terminal/sessions/{session['id']}/files").json()
    paths = {item["path"] for item in body["files"]}
    assert "note.txt" in paths
    assert "output" in paths


def test_viewer_cannot_create_sessions(client, make_key):
    viewer = make_key("viewer")
    response = client.post("/api/v1/terminal/sessions", headers=H(viewer))
    assert response.status_code == 403
