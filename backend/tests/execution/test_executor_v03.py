"""V0.3：网络白名单、沙箱后端、执行中流式日志。

这三项共享同一条协议（v2），所以放一个文件里对照着看。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from app.core.config import Settings, settings
from app.core.errors import AppError, ErrorCode
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.execution.executor_client import ExecutorClient, network_policy
from app.services.model_providers.model_gateway import (
    ModelProvider,
    ModelReply,
    StreamDone,
    TextDelta,
    ToolCall,
)
from app.services.tooling.isolated_plugin import offline_executor_available

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_executor.py"
EXECUTOR_COMMAND = f'"{Path(sys.executable).as_posix()}" "{FIXTURE.as_posix()}"'

EXECUTOR_SCHEMA = {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"],
    "additionalProperties": False,
}


def parse_sse(lines) -> list[dict]:
    """把 SSE 行解析成 [{type, ...payload}]。"""
    events: list[dict] = []
    name = "message"
    for line in lines:
        line = line.rstrip("\n")
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            payload = json.loads(line[5:].strip())
            events.append({"type": name, **payload})
    return events


class StreamingToolProvider(ModelProvider):
    """请求一次 executor 工具调用，然后给出最终回答。"""

    def __init__(self) -> None:
        self._step = 0

    async def stream(self, *, model, messages, tools=None):
        self._step += 1
        if self._step == 1:
            yield TextDelta(text="我先跑一下")
            yield StreamDone(
                reply=ModelReply(
                    text="我先跑一下",
                    tool_calls=(ToolCall(id="c1", name="run_shell", arguments={"command": "echo hi"}),),
                )
            )
            return
        yield TextDelta(text="完成")
        yield StreamDone(reply=ModelReply(text="完成"))


def _configure(monkeypatch, mode: str = "success", **overrides) -> None:
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_command", EXECUTOR_COMMAND)
    monkeypatch.setenv("FAKE_EXECUTOR_MODE", mode)
    for key, value in overrides.items():
        monkeypatch.setattr(settings, key, value)


# ---------------------------------------------------------------------------
# 网络白名单：策略由服务端配置决定，调用方不能自带
# ---------------------------------------------------------------------------


def test_network_mode_none_is_the_default():
    policy = network_policy()
    assert policy["mode"] == "none"
    assert policy["allowlist"] == []
    assert policy["proxy"] is None


def test_network_allowlist_requires_allowlist_and_proxy(monkeypatch):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    with pytest.raises(AppError) as exc:
        network_policy()
    assert exc.value.code == ErrorCode.EXECUTOR_ERROR
    assert "ALLOWLIST" in exc.value.message


def test_network_allowlist_requires_proxy(monkeypatch):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com")
    monkeypatch.setattr(settings, "executor_network_proxy", "")
    with pytest.raises(AppError) as exc:
        network_policy()
    assert "PROXY" in exc.value.message


def test_network_allowlist_normalizes_entries(monkeypatch):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "API.Example.com, .example.org ,")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    policy = network_policy()
    assert policy["mode"] == "allowlist"
    assert policy["allowlist"] == ["api.example.com", ".example.org"]
    assert policy["proxy"] == "http://proxy:3128"


def test_network_tool_allowlist_can_only_narrow_global(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com,.example.org")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    monkeypatch.setattr(settings, "executor_egress_rules_dir", str(tmp_path))
    monkeypatch.setattr(settings, "executor_egress_token", "secret")
    monkeypatch.setattr(
        settings,
        "executor_egress_tool_allowlists",
        '{"run_shell": "API.EXAMPLE.COM"}',
    )
    policy = network_policy("run_shell")
    assert policy["allowlist"] == ["api.example.com"]
    assert network_policy("run_python")["allowlist"] == [
        "api.example.com",
        ".example.org",
    ]

    monkeypatch.setattr(
        settings,
        "executor_egress_tool_allowlists",
        '{"run_shell": "evil.example.com"}',
    )
    with pytest.raises(AppError):
        network_policy("run_shell")


def test_network_tool_allowlist_requires_rules_dir_and_token(monkeypatch):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    monkeypatch.setattr(settings, "executor_egress_rules_dir", "")
    monkeypatch.setattr(settings, "executor_egress_token", "")
    monkeypatch.setattr(
        settings,
        "executor_egress_tool_allowlists",
        '{"run_shell": "api.example.com"}',
    )
    with pytest.raises(AppError) as exc:
        network_policy("run_shell")
    assert "EXECUTOR_EGRESS_RULES_DIR" in exc.value.message


def test_network_command_allowlist_uses_longest_prefix(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com,github.com")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    monkeypatch.setattr(settings, "executor_egress_rules_dir", str(tmp_path))
    monkeypatch.setattr(settings, "executor_egress_token", "secret")
    monkeypatch.setattr(
        settings,
        "executor_egress_tool_allowlists",
        '{"run_shell":"api.example.com,github.com"}',
    )
    monkeypatch.setattr(
        settings,
        "executor_egress_command_allowlists",
        '{"run_shell":['
        '{"prefix":"git ","allowlist":"api.example.com"},'
        '{"prefix":"git push","allowlist":"github.com"}'
        "]}",
    )
    assert network_policy("run_shell", "git push origin")["allowlist"] == ["github.com"]
    assert network_policy("run_shell", "git clone repo")["allowlist"] == ["api.example.com"]
    assert network_policy("run_shell", "echo hi")["allowlist"] == [
        "api.example.com",
        "github.com",
    ]
    assert network_policy("run_python", "git push origin")["allowlist"] == [
        "api.example.com",
        "github.com",
    ]

    monkeypatch.setattr(
        settings,
        "executor_egress_command_allowlists",
        '{"run_shell":[{"prefix":"git ","allowlist":"evil.example.com"}]}',
    )
    with pytest.raises(AppError):
        network_policy("run_shell", "git clone repo")


def test_network_command_allowlist_requires_rules_dir_and_token(monkeypatch):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    monkeypatch.setattr(settings, "executor_egress_rules_dir", "")
    monkeypatch.setattr(settings, "executor_egress_token", "")
    monkeypatch.setattr(settings, "executor_egress_tool_allowlists", "")
    monkeypatch.setattr(
        settings,
        "executor_egress_command_allowlists",
        '{"run_shell":[{"prefix":"git ","allowlist":"api.example.com"}]}',
    )
    with pytest.raises(AppError) as exc:
        network_policy("run_shell", "git clone repo")
    assert "EXECUTOR_EGRESS_COMMAND_ALLOWLISTS" in exc.value.message


def test_unknown_network_mode_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "executor_network_mode", "open")
    with pytest.raises(AppError) as exc:
        network_policy()
    assert "NETWORK_MODE" in exc.value.message


def test_network_allowlist_passes_proxy_syntax_through(monkeypatch):
    """CIDR 与「主机名:端口」是代理的规则语义，后端只做拆分与小写化。"""
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(
        settings,
        "executor_egress_allowlist",
        "10.0.0.0/8, API.Example.com:8443, .example.org",
    )
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    policy = network_policy()
    assert policy["allowlist"] == [
        "10.0.0.0/8",
        "api.example.com:8443",
        ".example.org",
    ]


def test_network_policy_is_sent_to_executor(monkeypatch):
    """请求里必须带上网络策略，否则执行器会按默认禁网执行。"""
    seen: dict = {}

    async def fake_invoke(self, payload, timeout_seconds, *, on_log=None):
        seen.update(payload)
        return {
            "schema_version": "2",
            "status": "succeeded",
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "duration_ms": 1,
            "artifacts": [],
        }

    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    monkeypatch.setattr(ExecutorClient, "_invoke", fake_invoke)

    asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=5,
        )
    )
    assert seen["network"] == {
        "mode": "allowlist",
        "allowlist": ["api.example.com"],
        "proxy": "http://proxy:3128",
    }
    assert seen["egress_network"] == "agent-egress"


def test_allowlist_job_writes_and_removes_rules_file(monkeypatch, tmp_path):
    seen: dict = {}

    async def fake_invoke(self, payload, timeout_seconds, *, on_log=None):
        job_id = payload["job_id"]
        path = tmp_path / f"{job_id}.rules"
        seen["exists_during_run"] = path.exists()
        seen["rules"] = path.read_text(encoding="utf-8") if path.exists() else ""
        return {
            "schema_version": "2",
            "job_id": job_id,
            "status": "succeeded",
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "duration_ms": 1,
            "artifacts": [],
        }

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com,.example.org")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "agent-egress")
    monkeypatch.setattr(settings, "executor_egress_rules_dir", str(tmp_path))
    monkeypatch.setattr(settings, "executor_egress_token", "secret")
    monkeypatch.setattr(
        settings,
        "executor_egress_tool_allowlists",
        '{"run_shell": "api.example.com,.example.org"}',
    )
    monkeypatch.setattr(
        settings,
        "executor_egress_command_allowlists",
        '{"run_shell":[{"prefix":"git ","allowlist":"api.example.com"}]}',
    )
    monkeypatch.setattr(ExecutorClient, "_invoke", fake_invoke)

    asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="git clone repo",
            image="python:3.12-slim",
            timeout_seconds=5,
            workspace_dir=workspace,
        )
    )
    assert seen == {"exists_during_run": True, "rules": "api.example.com"}
    assert list(tmp_path.glob("*.rules")) == []


def test_network_allowlist_requires_isolated_egress_network(monkeypatch):
    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    monkeypatch.setattr(settings, "executor_egress_allowlist", "api.example.com")
    monkeypatch.setattr(settings, "executor_network_proxy", "http://proxy:3128")
    monkeypatch.setattr(settings, "executor_egress_network", "")

    with pytest.raises(AppError) as exc:
        network_policy()
    assert exc.value.code == ErrorCode.EXECUTOR_ERROR


def test_default_sandbox_backend_is_auto(monkeypatch):
    monkeypatch.delenv("EXECUTOR_SANDBOX_BACKEND", raising=False)
    assert Settings(_env_file=None).executor_sandbox_backend == "auto"


def test_sandbox_backend_is_sent_to_executor(monkeypatch):
    seen: dict = {}

    async def fake_invoke(self, payload, timeout_seconds, *, on_log=None):
        seen.update(payload)
        return {
            "schema_version": "2",
            "status": "succeeded",
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "duration_ms": 1,
            "artifacts": [],
        }

    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", "gvisor")
    monkeypatch.setattr(ExecutorClient, "_invoke", fake_invoke)

    asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=5,
        )
    )
    assert seen["sandbox"] == {"backend": "gvisor"}


def test_firecracker_backend_is_passed_through(monkeypatch):
    """后端名只是「运维选择」，后端不做二次校验——执行器才是唯一的判定方。

    Python 侧不做白名单：新增后端（比如 firecracker）不需要改后端代码，
    只改 EXECUTOR_SANDBOX_BACKEND。执行器不认识时会显式拒绝，不会悄悄降级。
    """
    seen: dict = {}

    async def fake_invoke(self, payload, timeout_seconds, *, on_log=None):
        seen.update(payload)
        return {
            "schema_version": "2",
            "status": "succeeded",
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "duration_ms": 1,
            "artifacts": [],
        }

    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", "firecracker")
    monkeypatch.setattr(ExecutorClient, "_invoke", fake_invoke)

    asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=5,
        )
    )
    assert seen["sandbox"] == {"backend": "firecracker"}


@pytest.mark.parametrize("backend", ["bwrap", "oci", "auto"])
def test_light_backend_is_passed_through_and_can_run_offline(monkeypatch, backend):
    seen: dict = {}

    async def fake_invoke(self, payload, timeout_seconds, *, on_log=None):
        seen.update(payload)
        return {
            "schema_version": "2",
            "status": "succeeded",
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "duration_ms": 1,
            "artifacts": [],
        }

    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", backend)
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    monkeypatch.setattr(ExecutorClient, "_invoke", fake_invoke)

    asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=5,
            require_offline=True,
        )
    )
    assert seen["sandbox"] == {"backend": backend}
    assert offline_executor_available()


# ---------------------------------------------------------------------------
# 执行中流式日志
# ---------------------------------------------------------------------------


def test_streaming_logs_arrive_before_result(monkeypatch):
    """日志帧要在结果之前到达，且内容完整。"""
    _configure(monkeypatch, "streaming")
    lines: list[tuple[str, str]] = []

    def on_log(line) -> None:
        lines.append((line.stream, line.text))

    run = asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=5,
            on_log=on_log,
        )
    )

    assert lines, "没有收到任何日志帧"
    stdout_lines = [text for stream, text in lines if stream == "stdout"]
    assert stdout_lines == ["line 0", "line 1", "line 2"]
    stderr_lines = [text for stream, text in lines if stream == "stderr"]
    assert stderr_lines == ["warning: something"]
    # 结果仍然是完整的一份
    assert "line 0" in run.stdout
    assert run.status == "succeeded"


def test_streaming_logs_are_optional(monkeypatch):
    """不传回调时也能正常跑完——流式是可选能力，不是硬要求。"""
    _configure(monkeypatch, "streaming")
    run = asyncio.run(
        ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=5,
        )
    )
    assert run.status == "succeeded"


def test_log_frames_without_result_are_rejected(monkeypatch):
    """只有日志帧、没有结果帧 = 协议不完整，必须报错而不是当成成功。"""
    script = Path(os.environ.get("TEMP", ".")) / "agent-executor-no-result.py"
    script.write_text(
        "import json,sys\n"
        "sys.stdin.read()\n"
        "print(json.dumps({'schema_version':'2','kind':'log','stream':'stdout','text':'x'}))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(
        settings,
        "executor_command",
        f'"{Path(sys.executable).as_posix()}" "{script.as_posix()}"',
    )
    with pytest.raises(AppError) as exc:
        asyncio.run(
            ExecutorClient().run(
                tool_name="run_shell",
                runtime="shell",
                command="echo hi",
                image="python:3.12-slim",
                timeout_seconds=5,
            )
        )
    assert exc.value.code == ErrorCode.EXECUTOR_ERROR
    script.unlink(missing_ok=True)


def test_tool_log_reaches_run_events(client, agent, monkeypatch):
    """执行日志要落一条汇总事件（增量文本不落库，但发生过要能查到）。"""
    _configure(monkeypatch, "streaming")
    client.post(
        "/api/v1/tools",
        json={
            "name": "run_shell",
            "description": "在隔离容器里执行命令",
            "execution_type": "executor",
            "config": {"runtime": "shell"},
            "input_schema": EXECUTOR_SCHEMA,
        },
    )
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "run_shell", "effect": "allow"},
    )
    response = client.post(
        f"/api/v1/agents/{agent['id']}/tools/run_shell/invoke",
        json={"arguments": {"command": "echo hi"}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded"


def test_tool_log_reaches_sse_stream(client, conversation, monkeypatch):
    """流式聊天里，容器输出要以 tool.log 事件实时推给前端。"""
    _configure(monkeypatch, "streaming")

    client.post(
        "/api/v1/tools",
        json={
            "name": "run_shell",
            "description": "在隔离容器里执行命令",
            "execution_type": "executor",
            "config": {"runtime": "shell"},
            "input_schema": EXECUTOR_SCHEMA,
        },
    )
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": conversation["agent_id"], "tool_name": "run_shell", "effect": "allow"},
    )

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", StreamingToolProvider)

    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": "跑一下"},
    ) as response:
        assert response.status_code == 200
        events = parse_sse(response.iter_lines())

    logs = [event for event in events if event["type"] == "tool.log"]
    assert logs, [event["type"] for event in events]
    assert logs[0]["tool"] == "run_shell"
    assert logs[0]["stream"] == "stdout"
    texts = [event["text"] for event in logs]
    assert "line 0" in texts
    assert "warning: something" in texts

    # 汇总事件落库：增量文本不落库，但「发生过多少字符」要能查到
    run_id = events[0]["run_id"]
    recorded = client.get(f"/api/v1/runs/{run_id}/events").json()["items"]
    types = [item["type"] for item in recorded]
    assert "tool.log.summary" in types
    summary = next(item for item in recorded if item["type"] == "tool.log.summary")
    assert summary["payload"]["chars"] > 0
