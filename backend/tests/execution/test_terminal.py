"""受控命令控制台：白名单、控制字符拒绝、参数引用、审计与权限。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.api.v1.execution.terminal import _stream_execution
from app.core.config import settings
from app.services.execution import terminal
from app.services.execution.executor_client import ExecutorLogLine, ExecutorRun

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731


class _FakeClient:
    last: dict | None = None

    async def run(self, **kwargs) -> ExecutorRun:
        _FakeClient.last = kwargs
        on_log = kwargs.get("on_log")
        if on_log is not None:
            on_log(ExecutorLogLine(stream="stdout", text="streamed\n"))
        return ExecutorRun(
            status="succeeded",
            exit_code=0,
            stdout="file1\nfile2\n",
            stderr="",
            stdout_truncated=False,
            stderr_truncated=False,
            stdout_binary=False,
            stderr_binary=False,
            duration_ms=42,
            artifacts=[],
            workspace_dir=Path("."),
        )


@pytest.fixture(autouse=True)
def terminal_uses_executor(monkeypatch):
    """这些用例按执行器模式断言，不能被开发机 .env 的宿主直跑开关影响。"""
    monkeypatch.setattr(settings, "terminal_local_enabled", False)


@pytest.fixture
def fake_executor(monkeypatch):
    monkeypatch.setattr(terminal, "ExecutorClient", _FakeClient)
    _FakeClient.last = None
    return _FakeClient


def test_catalog_lists_the_whitelist(client):
    body = client.get("/api/v1/terminal/commands").json()
    assert "ls" in body["allowed_commands"]
    assert "rm" not in body["allowed_commands"]
    assert body["max_timeout_seconds"] >= 1


def test_exec_runs_a_whitelisted_command(client, fake_executor):
    response = client.post("/api/v1/terminal/exec", json={"command": "ls -la /workspace"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["command"] == "ls"
    assert body["status"] == "succeeded"
    assert body["stdout"] == "file1\nfile2\n"
    assert body["duration_ms"] == 42
    # 传给执行器的是逐 token 引用后的命令，不是用户原文
    assert fake_executor.last["command"] == "ls -la /workspace"
    assert fake_executor.last["runtime"] == "shell"


def test_exec_quotes_arguments(client, fake_executor):
    response = client.post("/api/v1/terminal/exec", json={"command": 'cat "a b.txt"'})
    assert response.status_code == 200
    assert fake_executor.last["command"] == "cat 'a b.txt'"


def test_stream_exec_emits_logs_and_result(client, fake_executor):
    response = client.post("/api/v1/terminal/exec/stream", json={"command": "ls"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [chunk for chunk in response.text.split("\n\n") if chunk.strip()]
    assert any("event: log" in event for event in events)
    completed = next(event for event in events if "event: completed" in event)
    data = json.loads(completed.split("data: ", 1)[1])
    assert data["result"]["stdout"] == "file1\nfile2\n"

    logs = client.get("/api/v1/audit-logs", params={"action": "terminal.exec"}).json()
    assert logs["total"] >= 1
    assert logs["items"][0]["decision"] == "allow"


def test_stream_exec_reports_validation_errors(client, fake_executor):
    response = client.post("/api/v1/terminal/exec/stream", json={"command": "rm -rf /"})
    assert response.status_code == 200
    assert "event: error" in response.text
    assert fake_executor.last is None


def test_stream_cancels_worker_when_client_aborts():
    async def scenario():
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def worker(_on_log) -> None:
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        stream = _stream_execution(worker)
        next_task = asyncio.create_task(stream.__anext__())
        await started.wait()
        next_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await next_task
        await asyncio.sleep(0)
        assert cancelled.is_set()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",
        "python -c 'print(1)'",
        "ls; rm -rf /",
        "cat /etc/passwd | grep root",
        "echo $(whoami)",
        "cat > /tmp/x",
        "ls `id`",
        "ls\nrm",
    ],
)
def test_dangerous_or_unknown_commands_are_rejected(client, fake_executor, command):
    response = client.post("/api/v1/terminal/exec", json={"command": command})
    assert response.status_code == 422, command
    assert fake_executor.last is None


@pytest.mark.parametrize(
    "command",
    [
        # find 的谓词能执行任意程序 / 删文件 / 写文件：
        # 这些命令里**没有任何被禁字符**，光靠字符黑名单拦不住。
        "find . -exec touch pwned +",
        "find . -execdir touch pwned +",
        "find . -ok touch pwned",
        "find . -okdir touch pwned",
        "find . -delete",
        "find . -fprintf out.txt hello",
        "find . -fprint out.txt",
        "find . -fls out.txt",
        "find . -name '*.txt' -exec sh -c 'id' +",
        # sort 的 -o / --output 会写文件。
        "sort -o out.txt",
        "sort -oout.txt",
        "sort --output=out.txt",
        "sort --output out.txt",
    ],
)
def test_write_and_exec_options_are_rejected(client, fake_executor, command):
    """白名单命令的危险选项一律拒绝。

    `find -exec` 是真实逃逸面：它让一个「只读」命令替我们执行任意程序。
    """
    response = client.post("/api/v1/terminal/exec", json={"command": command})
    assert response.status_code == 422, command
    assert fake_executor.last is None


def test_forbidden_option_matching():
    assert terminal.forbidden_option("find", ["find", ".", "-exec", "touch", "x", "+"]) == "-exec"
    assert terminal.forbidden_option("find", ["find", ".", "-delete"]) == "-delete"
    assert terminal.forbidden_option("sort", ["sort", "-o", "x"]) == "-o"
    assert terminal.forbidden_option("sort", ["sort", "-ox"]) == "-o"
    assert terminal.forbidden_option("sort", ["sort", "--output=x"]) == "--output"
    # 普通用法不受影响
    assert terminal.forbidden_option("find", ["find", ".", "-name", "*.py"]) is None
    assert terminal.forbidden_option("sort", ["sort", "-n"]) is None
    assert terminal.forbidden_option("grep", ["grep", "-e", "x"]) is None
    assert terminal.forbidden_option("ls", ["ls", "-la"]) is None


def test_catalog_reports_whether_sessions_are_enabled(client):
    body = client.get("/api/v1/terminal/commands").json()
    # 默认关闭：会话功能没开时前端不该显示会话入口。
    assert body["sessions_enabled"] is False


def test_timeout_is_clamped():
    assert terminal.clamp_timeout(None) == terminal.DEFAULT_TIMEOUT_SECONDS
    assert terminal.clamp_timeout(999) == terminal.MAX_TIMEOUT_SECONDS
    assert terminal.clamp_timeout(0.1) == 0.5


def test_viewer_cannot_execute(client, make_key, fake_executor):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/terminal/exec",
        json={"command": "ls"},
        headers=H(viewer),
    )
    assert response.status_code == 403


def test_exec_is_audited(client, fake_executor):
    client.post("/api/v1/terminal/exec", json={"command": "ls"})
    logs = client.get("/api/v1/audit-logs", params={"action": "terminal.exec"}).json()
    assert logs["total"] >= 1
    assert logs["items"][0]["decision"] == "allow"


def test_exec_audit_is_written_before_the_command_runs(client, monkeypatch):
    """先审计后执行：执行器启动之前，allow 审计已经在库里了。"""
    seen: dict = {}

    class _CheckingClient(_FakeClient):
        async def run(self, **kwargs):
            from sqlalchemy import select

            from app.db.session import SessionLocal
            from app.models.entities import AuditLog

            with SessionLocal() as db:
                rows = db.scalars(select(AuditLog).where(AuditLog.action == "terminal.exec")).all()
            seen["decisions"] = [row.decision for row in rows]
            return await _FakeClient.run(self, **kwargs)

    monkeypatch.setattr(terminal, "ExecutorClient", _CheckingClient)
    response = client.post("/api/v1/terminal/exec", json={"command": "ls"})
    assert response.status_code == 200, response.text
    assert seen["decisions"] == ["allow"]


def test_denied_commands_leave_a_trace(client, fake_executor):
    client.post("/api/v1/terminal/exec", json={"command": "rm -rf /"})
    logs = client.get("/api/v1/audit-logs", params={"action": "terminal.exec"}).json()
    assert logs["total"] >= 1
    assert logs["items"][0]["decision"] == "deny"


def test_executor_disabled_returns_501(client):
    # 不替换 ExecutorClient：真实实现会因 executor_enabled=False 抛 501
    response = client.post("/api/v1/terminal/exec", json={"command": "ls"})
    assert response.status_code == 501
