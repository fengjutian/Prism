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

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.execution.executor_client import ExecutorClient, parse_log_line

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_executor.py"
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
    """协议 v2：日志帧是 `{"kind":"log",...}`。"""
    assert parse_log_line('{"kind":"log","stream":"stdout","text":"hello"}') == ("stdout", "hello")
    assert parse_log_line('{"kind":"log","text":"hello"}') == ("stdout", "hello")


def test_parse_log_line_ignores_non_log_frames():
    """不是日志帧就返回 None——调用方要能区分「这不是日志」和「空日志」。

    结果帧、非法 JSON、字段类型不对，都不是日志帧。
    """
    assert parse_log_line('{"kind":"result","status":"succeeded"}') is None
    assert parse_log_line("panic: something broke") is None
    assert parse_log_line("{不是合法 JSON") is None
    assert parse_log_line('{"kind":"log","stream":1,"text":"x"}') is None
    assert parse_log_line('{"kind":"log","stream":"stdout","text":null}') is None


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


def test_client_receives_log_lines(monkeypatch):
    _configure(monkeypatch, "streaming")
    lines: list[tuple[str, str]] = []

    async def run():
        return await ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=10,
            on_log=lambda line: lines.append((line.stream, line.text)),
        )

    result = asyncio.run(run())

    assert [text for _, text in lines] == ["line 0", "line 1", "line 2", "warning: something"]
    assert lines[0][0] == "stdout"
    assert lines[-1][0] == "stderr"
    # 日志不影响最终结果
    assert result.status == "succeeded"
    assert "line 0" in result.stdout


def test_client_reads_result_line_larger_than_default_stream_limit(monkeypatch):
    """结果帧是单行 JSON，合法大输出不能被 asyncio 默认的 64 KiB 行上限打断。"""
    _configure(monkeypatch, "large")

    async def run():
        return await ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=10,
        )

    result = asyncio.run(run())
    assert len(result.stdout) == 70_000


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


def test_non_ndjson_lines_are_not_treated_as_logs(monkeypatch):
    """不是 NDJSON 的行不会被当成日志——它会被记录成 warning。

    协议 v2 里执行器的 stderr 走结果帧的 `stderr` 字段，
    stdout 上的杂音不是日志帧，硬塞进 `tool.log` 只会污染事件流。
    """
    _configure(monkeypatch, "garbage")
    lines: list[tuple[str, str]] = []

    async def run():
        return await ExecutorClient().run(
            tool_name="run_shell",
            runtime="shell",
            command="echo hi",
            image="python:3.12-slim",
            timeout_seconds=10,
            on_log=lambda line: lines.append((line.stream, line.text)),
        )

    with pytest.raises(AppError):
        asyncio.run(run())
    assert lines == []


# ---------------------------------------------------------------------------
# 运行事件
# ---------------------------------------------------------------------------


def test_tool_log_lines_are_summarised_into_run_events(client, agent, conversation, monkeypatch):
    """增量日志不落库——只留一条汇总事件。

    日志可能有几十万行，全存进 RunEvent 会把库撑爆；
    实时全文走 SSE 通道，重连方知道「有过这些输出」但拿不回全文。
    """
    _configure(monkeypatch, "streaming")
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
    summaries = [item for item in events["items"] if item["type"] == "tool.log.summary"]
    assert summaries, "有日志就该有汇总事件"
    assert summaries[0]["payload"]["tool"] == "run_shell"
    assert summaries[0]["payload"]["chars"] > 0
    # 增量文本不落库
    assert [item for item in events["items"] if item["type"] == "tool.log"] == []


def test_log_lines_do_not_leak_into_the_tool_result(client, agent, monkeypatch):
    """日志是给人看的，不该进工具结果——那会污染给模型看的上下文。"""
    _configure(monkeypatch, "streaming")
    _create_tool(client)
    _allow(client, agent, "run_shell")

    body = _invoke(client, agent, "run_shell", {"command": "echo hi"}).json()
    serialized = json.dumps(body["result"], ensure_ascii=False)
    # stdout 本身就有 "line 0"（执行器自己报的），但只能有一份——
    # 日志帧要是被再拼一遍，这里就会是 2。
    assert serialized.count("line 0") == 1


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
    assert [item for item in events["items"] if item["type"].startswith("tool.log")] == []


# ---------------------------------------------------------------------------
# 实时流
# ---------------------------------------------------------------------------


def test_streaming_chat_emits_tool_log_events(client, agent, conversation, monkeypatch):
    _configure(monkeypatch, "streaming")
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
    assert "line 0" in body
    # 日志事件排在工具结果之前（它是"执行中"发生的）
    assert body.index("tool.log") < body.index("tool.result")


def test_streaming_chat_without_logs_has_no_tool_log_events(client, agent, conversation, monkeypatch):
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
