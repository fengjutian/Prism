"""执行器网络策略：白名单 + `host` 永远拒绝。

网络是沙箱逃逸与数据外泄的主要通道，所以它跟镜像走同一套信任级别：
**平台级白名单说了算**，工具只能在白名单里挑。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.executor_policy import validate_network

FIXTURE = Path(__file__).parent / "fixtures" / "fake_executor.py"
EXECUTOR_COMMAND = f'"{Path(sys.executable).as_posix()}" "{FIXTURE.as_posix()}"'

EXECUTOR_SCHEMA = {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"],
    "additionalProperties": False,
}


def _configure(monkeypatch, **overrides) -> None:
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_command", EXECUTOR_COMMAND)
    for key, value in overrides.items():
        monkeypatch.setattr(settings, key, value)


def _create_tool(client, name: str = "run_shell", **config) -> dict:
    response = client.post(
        "/api/v1/tools",
        json={
            "name": name,
            "description": "在隔离容器里执行命令",
            "execution_type": "executor",
            "config": {"runtime": "shell", **config},
            "input_schema": EXECUTOR_SCHEMA,
        },
    )
    return response


def _allow(client, agent: dict, name: str) -> None:
    response = client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": name, "effect": "allow"},
    )
    assert response.status_code == 201, response.text


def _invoke(client, agent: dict, name: str, command: str = "echo hi"):
    return client.post(
        f"/api/v1/agents/{agent['id']}/tools/{name}/invoke",
        json={"arguments": {"command": command}},
    )


# ---------------------------------------------------------------------------
# 纯函数：validate_network
# ---------------------------------------------------------------------------


def test_network_defaults_to_none():
    assert validate_network(None) == "none"
    assert validate_network("") == "none"
    assert validate_network("   ") == "none"


def test_none_is_allowed_even_without_an_allowlist():
    """关掉网络永远不是提权——它不需要在白名单里。"""

    assert validate_network("none", allowlist="") == "none"


def test_a_network_outside_the_allowlist_is_denied():
    with pytest.raises(AppError) as excinfo:
        validate_network("corp-net", allowlist="")
    assert excinfo.value.code == ErrorCode.POLICY_DENIED
    assert excinfo.value.status_code == 403


def test_a_network_inside_the_allowlist_is_accepted():
    assert validate_network("corp-net", allowlist="corp-net") == "corp-net"
    assert validate_network("corp-net", allowlist="other, corp-net") == "corp-net"


def test_host_is_denied_even_when_it_is_in_the_allowlist():
    """host 把容器接进宿主机网络栈，能访问宿主机所有端口——白名单也不能开。"""

    with pytest.raises(AppError) as excinfo:
        validate_network("host", allowlist="host,corp-net")
    assert excinfo.value.code == ErrorCode.POLICY_DENIED
    assert "host" in excinfo.value.message


@pytest.mark.parametrize(
    "value",
    ["--network", "-rf", "net/1", "net 1", "net:1", "a" * 65],
)
def test_malformed_network_names_are_rejected(value: str):
    with pytest.raises(AppError) as excinfo:
        validate_network(value, allowlist="*")
    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR


# ---------------------------------------------------------------------------
# 注册时：配置错误当场暴露
# ---------------------------------------------------------------------------


def test_registration_rejects_a_network_outside_the_allowlist(client, monkeypatch):
    monkeypatch.setattr(settings, "executor_network_allowlist", "")

    response = _create_tool(client, network="corp-net")

    assert response.status_code == 403, response.text
    body = response.json()
    assert body["error"]["code"] == "policy_denied"
    assert "corp-net" in body["error"]["message"]


def test_registration_rejects_the_host_network(client, monkeypatch):
    """就算运维把 host 写进白名单，平台也不放行。"""

    monkeypatch.setattr(settings, "executor_network_allowlist", "host")

    response = _create_tool(client, network="host")

    assert response.status_code == 403, response.text


def test_registration_accepts_a_network_inside_the_allowlist(client, monkeypatch):
    monkeypatch.setattr(settings, "executor_network_allowlist", "corp-net")

    response = _create_tool(client, network="corp-net")

    assert response.status_code == 201, response.text
    assert response.json()["config"]["network"] == "corp-net"


def test_registration_without_network_is_unchanged(client, monkeypatch):
    """不声明网络 = 禁网，既有行为不变。"""

    monkeypatch.setattr(settings, "executor_network_allowlist", "")

    response = _create_tool(client)

    assert response.status_code == 201, response.text
    assert "network" not in response.json()["config"]


# ---------------------------------------------------------------------------
# 执行时：白名单收紧后老工具立刻失效
# ---------------------------------------------------------------------------


def test_execution_is_denied_after_the_allowlist_is_tightened(
    client, agent, monkeypatch
):
    """注册时放行、之后白名单收紧 → 执行时必须再拦一次。"""

    monkeypatch.setattr(settings, "executor_network_allowlist", "corp-net")
    created = _create_tool(client, network="corp-net")
    assert created.status_code == 201, created.text
    _allow(client, agent, "run_shell")

    # 运维收紧白名单
    monkeypatch.setattr(settings, "executor_network_allowlist", "")

    response = _invoke(client, agent, "run_shell")

    # 工具调用接口按「调用记录」返回：失败也记在记录里，不是 HTTP 错误
    body = response.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "policy_denied"
    assert "corp-net" in body["error_message"]


def test_the_network_reaches_the_executor(client, agent, monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "executor_network_allowlist", "corp-net")
    monkeypatch.setenv("FAKE_EXECUTOR_MODE", "echo_network")
    created = _create_tool(client, network="corp-net")
    assert created.status_code == 201, created.text
    _allow(client, agent, "run_shell")

    response = _invoke(client, agent, "run_shell")

    assert response.status_code == 200, response.text
    echoed = json.loads(response.json()["result"]["stdout"])
    assert echoed == {"network": "corp-net", "has_network": True}


def test_no_network_field_is_sent_when_none_is_requested(client, agent, monkeypatch):
    """不请求网络时字段**整个不出现**——老执行器（deny_unknown_fields）照常工作。"""

    _configure(monkeypatch)
    monkeypatch.setattr(settings, "executor_network_allowlist", "corp-net")
    monkeypatch.setenv("FAKE_EXECUTOR_MODE", "echo_network")
    created = _create_tool(client)
    assert created.status_code == 201, created.text
    _allow(client, agent, "run_shell")

    response = _invoke(client, agent, "run_shell")

    assert response.status_code == 200, response.text
    echoed = json.loads(response.json()["result"]["stdout"])
    assert echoed == {"network": None, "has_network": False}


# ---------------------------------------------------------------------------
# Rust 侧：参数与硬边界
# ---------------------------------------------------------------------------


def _rust_binary() -> Path:
    root = Path(__file__).resolve().parents[2]
    name = "agent-executor.exe" if os.name == "nt" else "agent-executor"
    return root / "rust-executor" / "target" / "debug" / name


def test_rust_binary_is_built_and_accepts_the_network_field(tmp_path):
    """真实 Rust 二进制 × 假 docker：协议新增的 network 字段能被接受。

    Rust 侧 ExecutionRequest 是 deny_unknown_fields——**新后端配旧二进制
    会把整个请求拒掉**，所以这条用例是升级顺序的守门人。
    """

    binary = _rust_binary()
    if not binary.exists():
        pytest.skip("rust-executor 未构建（cargo build）")

    import subprocess

    workspace = tmp_path / "ws"
    (workspace / "output").mkdir(parents=True)
    payload = {
        "schema_version": "1",
        "tool": "shell",
        "image": "python:3.12-slim",
        "argv": ["sh", "-lc", "echo hi"],
        "workspace_dir": str(workspace),
        "timeout_seconds": 5.0,
        "network": "corp-net",
    }
    env = dict(os.environ)
    env["AGENT_EXECUTOR_DOCKER_BIN"] = (
        f'"{Path(sys.executable).as_posix()}" '
        f'"{(Path(__file__).parent / "fixtures" / "fake_docker.py").as_posix()}"'
    )
    proc = subprocess.run(
        [str(binary)],
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        timeout=30,
        env=env,
    )
    body = json.loads(proc.stdout.decode("utf-8"))
    assert body["status"] == "succeeded", body
