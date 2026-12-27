"""executor runtime=monty：纯计算 Python 的轻量执行后端。"""

import asyncio

import pytest

from app.core.errors import AppError
from app.models.entities import ToolDefinition
from app.services.tooling.core.executor import execute_tool
from app.services.tooling.core.validation import assert_executor_config

COMMAND_SCHEMA = {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"],
}


def _tool(name: str = "run_python") -> ToolDefinition:
    return ToolDefinition(
        name=name,
        execution_type="executor",
        config={"runtime": "monty"},
        timeout_seconds=5,
    )


def test_monty_runtime_executes_python_without_docker():
    result = asyncio.run(execute_tool(_tool(), {"command": "print(1 + 1)\n21 * 2"}))

    assert result["exit_code"] == 0
    assert result["stdout"] == "2\n"
    assert result["result"] == 42
    assert result["artifacts"] == []


def test_monty_runtime_reports_python_errors():
    result = asyncio.run(execute_tool(_tool(), {"command": "1 / 0"}))

    assert result["exit_code"] == 1
    assert "ZeroDivisionError" in result["stderr"]


def test_monty_runtime_rejects_shell_exec():
    with pytest.raises(AppError):
        asyncio.run(execute_tool(_tool("shell.exec"), {"command": "print(1)"}))


def test_validation_allows_monty_runtime_and_rejects_unsupported_capabilities():
    assert_executor_config("executor", {"runtime": "monty"}, COMMAND_SCHEMA)

    for config in (
        {"runtime": "monty", "image": "python:3.12-slim"},
        {"runtime": "monty", "inputs": [{"source": "artifact", "target": "/workspace/in"}]},
        {"runtime": "monty", "network": "allowlist"},
    ):
        with pytest.raises(AppError):
            assert_executor_config("executor", config, COMMAND_SCHEMA)

    # 显式 none 网络仍然允许（等同没有网络能力）
    assert_executor_config("executor", {"runtime": "monty", "network": "none"}, COMMAND_SCHEMA)
