"""终端宿主直跑后端：边界校验、执行、超时、输出上限与审计。

宿主模式**没有容器隔离**，所以这里的用例重点不是「能不能跑」，而是
「开了之后哪些东西被额外挡住了」：`find`、绝对路径、`..`、`~`。
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import time
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.execution import terminal, terminal_local
from app.services.execution.executor_client import LOG_TRUNCATED_NOTICE

HAS_PWD = shutil.which("pwd", path=terminal_local.search_path()) is not None


@pytest.fixture(autouse=True)
def _executor_default(monkeypatch):
    """默认断言执行器后端，不能被开发机 .env 的宿主直跑开关影响。"""
    monkeypatch.setattr(settings, "terminal_local_enabled", False)


@pytest.fixture
def host_mode(monkeypatch):
    """打开宿主直跑（默认关闭）。"""
    monkeypatch.setattr(settings, "terminal_local_enabled", True)


def test_catalog_reports_host_backend(client, host_mode):
    body = client.get("/api/v1/terminal/commands").json()
    assert body["backend"] == "host"


def test_default_backend_is_executor(client):
    body = client.get("/api/v1/terminal/commands").json()
    assert body["backend"] == "executor"


@pytest.mark.parametrize(
    "command",
    [
        "cat /etc/passwd",  # 绝对路径
        "cat C:/Windows/win.ini",  # Windows 盘符
        "cat ../secret.txt",  # 上一级
        "cat ~/.ssh/id_rsa",  # 家目录
        "grep --file=/etc/passwd x",  # 长选项带绝对路径
        "grep -f../secret.txt x",  # 短选项连写路径（coreutils 会把 ../ 当 -f 的值）
        "find . -name '*.py'",  # 宿主上直接禁用
    ],
)
def test_host_mode_rejects_access_outside_the_workspace(client, host_mode, command):
    response = client.post("/api/v1/terminal/exec", json={"command": command})
    assert response.status_code == 422, response.text
    assert "宿主模式" in response.json()["error"]["message"]


def test_host_restrictions_do_not_touch_the_shared_whitelist():
    """宿主限制是**额外**的一层：白名单本身仍然认 find。"""
    assert terminal.validate_argv(["find", ".", "-name", "*.py"]) == "find"


def test_host_restrictions_apply_per_token_not_per_substring():
    # 普通参数不受影响：只有「长得像工作区外路径」的 token 才被拒。
    assert terminal_local._path_violation("README.md") is None
    assert terminal_local._path_violation("src/main.py") is None
    assert terminal_local._path_violation("-la") is None
    assert terminal_local._path_violation(".") is None
    assert terminal_local._path_violation("/etc/hosts") == "绝对路径"
    assert terminal_local._path_violation("..") == "上级目录（..）"
    # 连写形式：路径藏在选项值里，只看整个 token 会漏。
    assert terminal_local._path_violation("-f../secret") == "上级目录（..）"
    assert terminal_local._path_violation("--file=/etc/passwd") == "绝对路径"


@pytest.mark.skipif(not HAS_PWD, reason="宿主上没有 pwd 可执行文件（Windows 需要 Git 的 usr\\bin）")
def test_host_mode_runs_command(client, host_mode):
    response = client.post("/api/v1/terminal/exec", json={"command": "pwd"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["backend"] == "host"
    assert body["status"] == "succeeded"
    assert body["exit_code"] == 0
    # 单次执行的 cwd 是临时目录：不该是后端进程的工作目录。
    assert body["stdout"].strip()


@pytest.mark.skipif(not HAS_PWD, reason="宿主上没有 pwd 可执行文件")
def test_host_mode_is_audited_with_backend(client, host_mode):
    client.post("/api/v1/terminal/exec", json={"command": "pwd"})
    logs = client.get("/api/v1/audit-logs", params={"action": "terminal.exec"}).json()
    assert logs["total"] >= 1
    assert logs["items"][0]["decision"] == "allow"
    assert logs["items"][0]["detail"]["backend"] == "host"


@pytest.mark.skipif(not HAS_PWD, reason="宿主上没有 pwd 可执行文件")
def test_session_reuses_host_cwd(client, host_mode, monkeypatch):
    monkeypatch.setattr(settings, "terminal_sessions_enabled", True)
    created = client.post("/api/v1/terminal/sessions").json()
    session_id = created["id"]
    try:
        first = client.post(f"/api/v1/terminal/sessions/{session_id}/exec", json={"command": "pwd"})
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["backend"] == "host"
        assert "agent-session-" in body["stdout"]

        # cd 是会话状态：宿主模式靠 cwd 传递，不拼 `cd ... &&` 前缀。
        cd = client.post(f"/api/v1/terminal/sessions/{session_id}/exec", json={"command": "cd output"})
        assert cd.status_code == 200, cd.text

        second = client.post(f"/api/v1/terminal/sessions/{session_id}/exec", json={"command": "pwd"}).json()
        assert second["stdout"].strip().endswith("output")
        assert second["cwd"] == "output"
    finally:
        client.delete(f"/api/v1/terminal/sessions/{session_id}")


def test_output_is_capped(monkeypatch, tmp_path):
    # 下限 1024：配置成更小的值也按 1024 截断，避免自己把输出裁得太狠。
    monkeypatch.setattr(settings, "executor_max_output_bytes", 64)
    run = asyncio.run(
        terminal_local.run(
            [sys.executable, "-c", "print('x' * 5000)"],
            cwd=tmp_path,
            timeout_seconds=30,
        )
    )
    assert run.status == "succeeded"
    assert run.stdout_truncated is True
    assert len(run.stdout) <= 1024


def test_host_run_streams_complete_lines(tmp_path):
    lines: list[tuple[str, str]] = []
    run = asyncio.run(
        terminal_local.run(
            [sys.executable, "-c", "print('a'); print('b')"],
            cwd=tmp_path,
            timeout_seconds=30,
            on_log=lambda line: lines.append((line.stream, line.text)),
        )
    )
    assert run.status == "succeeded"
    assert lines == [("stdout", "a"), ("stdout", "b")]


def test_host_streaming_is_capped(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "executor_max_output_bytes", 64)
    lines: list[tuple[str, str]] = []
    asyncio.run(
        terminal_local.run(
            [sys.executable, "-c", "print('x' * 5000)"],
            cwd=tmp_path,
            timeout_seconds=30,
            on_log=lambda line: lines.append((line.stream, line.text)),
        )
    )
    assert any(text == LOG_TRUNCATED_NOTICE for _, text in lines)
    logged = sum(len(text.encode("utf-8")) for _, text in lines if text != LOG_TRUNCATED_NOTICE)
    assert logged <= 1024


def test_timeout_kills_the_process(tmp_path):
    started = time.monotonic()
    run = asyncio.run(
        terminal_local.run(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=tmp_path,
            timeout_seconds=0.5,
        )
    )
    assert run.status == "timeout"
    assert run.exit_code is None
    # 不能等到 30 秒：超时必须真的杀掉子进程。
    assert time.monotonic() - started < 10


def test_environment_is_minimal(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAGENT_TEST_SECRET", "s3cret")
    env = terminal_local.build_env(tmp_path)
    assert "OPENAGENT_TEST_SECRET" not in env
    assert env["HOME"] == str(tmp_path)
    assert env["PATH"]


def test_search_path_prefers_configured_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "terminal_local_path", str(tmp_path))
    assert terminal_local.search_path().startswith(str(tmp_path))


def test_missing_executable_reports_501():
    with pytest.raises(AppError) as exc:
        terminal_local.resolve("definitely-not-a-real-command-xyz")
    assert exc.value.status_code == 501
    assert "宿主上找不到命令" in exc.value.message


def test_host_run_uses_absolute_executable(tmp_path):
    """解析结果是绝对路径：不依赖 CreateProcess 的「当前目录优先」查找。"""
    resolved = terminal_local.resolve("pwd") if HAS_PWD else None
    if resolved is None:
        pytest.skip("宿主上没有 pwd 可执行文件")
    assert Path(resolved).is_absolute()
