"""执行器流式日志：容器输出边跑边进事件流。

用 `tests/fixtures/fake_executor.py` 代替真实 Docker：它把日志行以 NDJSON 写在自己
的 stderr 上（与 Rust 侧 `LogLine` 同格式），验证 Python 侧读得对、事件记得对、
实时流里能看见。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from app.core.config import settings
from app.services.executor_client import ExecutorClient, parse_log_line

FIXTURE = Path(__file__).parent / "fixtures" / "fake_executor.py"
EXECUTOR_COMMAND = f'"{Path(sys.executable).as_posix()}" "{FIXTURE.as_posix()}"'

EXECUTOR_SCHEMA = {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"],
    "additionalProperties": False,
}


def _configure(monkeypatch, mode: str = "success") -> None:
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_command", EXECUTOR_COMMAND)
    monkeypatch.setenv("FAKE_EXECUTOR_MODE", mode)


def _create_tool(client, name: str = "run_shell") -> dict:
    response = client.post(
        "/api/v1/tools",
        json={
            "name": name,
            "description": "在隔离容器里执行命令",
            "execution_type": "executor",
            "config": {"runtime": "shell"},
            "input_schema": EXECUTOR_SCHEMA,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _allow(client, agent: dict, name: str) -> None:
    response = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": name, "effect": "allow"},
    )
    assert response.status_code == 201, response.text


def _invoke(client, agent: dict, name: str, arguments: dict):
    return client.post(
        f"/api/v1/agents/{agent['id']}/tools/{name}/invoke",
        json={"arguments": arguments},
    )


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def test_parse_log_line_reads_ndjson():
    assert parse_log_line('{"stream":"stdout","text":"hello"}') == ("stdout", "hello")


def test_parse_log_line_falls_back_to_raw_stderr():
    """认不出来的行按原始 stderr 处理——执行器崩了也要能显示它说了什么。"""
    assert parse_log_line("panic: something broke") == ("stderr", "panic: something broke")
    assert parse_log_line("{不是合法 JSON") == ("stderr", "{不是合法 JSON")
    # 字段类型不对也不能当 NDJSON
    assert parse_log_line('{"stream":1,"text":"x"}') == ("stderr", '{"stream":1,"text":"x"}')


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


def test_client_receives_log_lines(monkeypatch):
    _configure(monkeypatch, "stream_logs")
    lines: list[tuple[str, str]] = []

    async def run():
        return await ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=10,
            on_log=lambda stream, text: lines.append((stream, text)),
        )

    result = asyncio.run(run())

    assert [text for _, text in lines] == ["第 0 步", "第 1 步", "第 2 步", "一条警告"]
    assert lines[0][0] == "stdout"
    assert lines[-1][0] == "stderr"
    # 日志不影响最终结果
    assert result.status == "succeeded"
    assert "done" in result.stdout


def test_client_without_log_callback_still_works(monkeypatch):
    """老执行器没有日志时，一切照旧。"""
    _configure(monkeypatch, "success")

    async def run():
        return await ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=10,
        )

    result = asyncio.run(run())
    assert result.status == "succeeded"


def test_client_surfaces_raw_stderr_line(monkeypatch):
    _configure(monkeypatch, "raw_stderr")
    lines: list[tuple[str, str]] = []

    async def run():
        return await ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=10,
            on_log=lambda stream, text: lines.append((stream, text)),
        )

    asyncio.run(run())
    assert lines == [("stderr", "这不是 NDJSON，只是一句抱怨")]


# ---------------------------------------------------------------------------
# 运行事件
# ---------------------------------------------------------------------------


def test_tool_log_lines_are_recorded_as_run_events(client, agent, conversation, monkeypatch):
    _configure(monkeypatch, "stream_logs")
    _create_tool(client)
    _allow(client, agent, "run_shell")

    # 走聊天：直接调工具不会产生 Run 记录，只有 Agent 运行才有运行事件
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": 'CALL:run_shell {"command": "echo hi"}'},
    )
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]

    events = client.get(f"/api/v1/runs/{run_id}/events", params={"limit": 100}).json()
    logs = [item for item in events["items"] if item["type"] == "tool.log"]
    assert [item["payload"]["text"] for item in logs] == [
        "第 0 步",
        "第 1 步",
        "第 2 步",
        "一条警告",
    ]
    assert logs[0]["payload"]["stream"] == "stdout"
    assert logs[0]["payload"]["tool"] == "run_shell"


def test_log_lines_do_not_leak_into_the_tool_result(client, agent, monkeypatch):
    """日志是给人看的，不该进工具结果——那会污染给模型看的上下文。"""
    _configure(monkeypatch, "stream_logs")
    _create_tool(client)
    _allow(client, agent, "run_shell")

    body = _invoke(client, agent, "run_shell", {"command": "echo hi"}).json()
    serialized = json.dumps(body["result"], ensure_ascii=False)
    assert "第 0 步" not in serialized


def test_no_log_events_when_executor_writes_none(client, agent, conversation, monkeypatch):
    _configure(monkeypatch, "success")
    _create_tool(client)
    _allow(client, agent, "run_shell")

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": 'CALL:run_shell {"command": "echo hi"}'},
    )
    run_id = response.json()["run_id"]
    events = client.get(f"/api/v1/runs/{run_id}/events", params={"limit": 100}).json()
    assert [item for item in events["items"] if item["type"] == "tool.log"] == []


# ---------------------------------------------------------------------------
# 实时流
# ---------------------------------------------------------------------------


def test_streaming_chat_emits_tool_log_events(client, agent, conversation, monkeypatch):
    _configure(monkeypatch, "stream_logs")
    _create_tool(client)
    _allow(client, agent, "run_shell")

    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": 'CALL:run_shell {"command": "echo hi"}'},
    ) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())

    assert "tool.log" in body
    assert "第 0 步" in body
    # 日志事件排在工具结果之前（它是"执行中"发生的）
    assert body.index("tool.log") < body.index("tool.result")


def test_streaming_chat_without_logs_has_no_tool_log_events(
    client, agent, conversation, monkeypatch
):
    _configure(monkeypatch, "success")
    _create_tool(client)
    _allow(client, agent, "run_shell")

    with client.stream(
        "POST",
        f"/api/v1/conversations/{conversation['id']}/messages/stream",
        json={"content": 'CALL:run_shell {"command": "echo hi"}'},
    ) as response:
        body = "".join(response.iter_text())

    assert "tool.call" in body
    assert "tool.log" not in body
