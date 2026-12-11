"""插件化工具协议：发现、执行、治理链与权限。

重点不在"插件能跑"，而在**插件不改变治理链的性质**：
注册 ≠ 有执行能力，默认拒绝，参数要过 Schema，调用要留审计。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.integrations import plugins
from app.services.tooling.core import executor as tool_executor

# 一个最小可用的插件实现：回显 text。
ECHO_PLUGIN = """
import json, sys
request = json.loads(sys.stdin.readline())
text = (request.get("arguments") or {}).get("text", "")
print(json.dumps({"ok": True, "result": {"echo": text}}, ensure_ascii=False))
"""

# 返回失败
FAILING_PLUGIN = """
import json, sys
sys.stdin.readline()
print(json.dumps({"ok": False, "error": "故意的失败"}, ensure_ascii=False))
"""

# 不是 JSON
GARBAGE_PLUGIN = """
import sys
sys.stdin.readline()
print("this is not json")
"""

# 多行输出（协议只允许一行）
MULTILINE_PLUGIN = """
import json, sys
sys.stdin.readline()
print(json.dumps({"ok": True, "result": {}}))
print(json.dumps({"ok": True, "result": {}}))
"""

# 非零退出码
CRASHING_PLUGIN = """
import sys
sys.stdin.readline()
sys.stderr.write("boom\\n")
sys.exit(3)
"""

# 超时
SLOW_PLUGIN = """
import sys, time
sys.stdin.readline()
time.sleep(30)
"""

# 探测环境变量：插件不该看到主进程的密钥
ENV_PROBE_PLUGIN = """
import json, os, sys
sys.stdin.readline()
print(json.dumps({"ok": True, "result": {"keys": sorted(os.environ)}}, ensure_ascii=False))
"""

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "additionalProperties": False,
}


def _write_plugin(root: Path, name: str, source: str, manifest: dict | None = None) -> Path:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "main.py").write_text(source, encoding="utf-8")
    payload = {
        "name": name,
        "description": f"{name} 插件",
        "input_schema": SCHEMA,
        "timeout_seconds": 5,
        "read_only": True,
        "command": [sys.executable, "main.py"],
    }
    if manifest:
        payload.update(manifest)
    (directory / "plugin.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return directory


@pytest.fixture
def plugin_root(tmp_path, monkeypatch):
    """把插件目录指到临时目录，避免测试碰到仓库里的示例插件。"""
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    return root


@pytest.fixture
def echo_plugin(plugin_root):
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN)
    return plugin_root


def _run(coro):
    return asyncio.run(coro)


def _spec(name: str = "demo"):
    spec = plugins.find_plugin(name)
    assert spec is not None, f"插件 {name} 没被发现"
    return spec


# ---------------------------------------------------------------------------
# 发现与清单校验
# ---------------------------------------------------------------------------


def test_discover_finds_valid_plugin(echo_plugin):
    specs = plugins.discover_plugins()
    assert [spec.name for spec in specs] == ["demo"]
    assert specs[0].read_only is True
    assert specs[0].timeout_seconds == 5


def test_discover_returns_empty_when_directory_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "plugin_dir", str(tmp_path / "nope"))
    assert plugins.discover_plugins() == []


def test_discover_skips_broken_manifest_but_keeps_good_one(plugin_root):
    _write_plugin(plugin_root, "good", ECHO_PLUGIN)
    broken = plugin_root / "broken"
    broken.mkdir()
    (broken / "plugin.json").write_text("{ not json", encoding="utf-8")

    assert [spec.name for spec in plugins.discover_plugins()] == ["good"]


def test_manifest_rejects_bad_name(plugin_root):
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"name": "Demo"})
    assert plugins.discover_plugins() == []


def test_manifest_rejects_missing_schema(plugin_root):
    directory = _write_plugin(plugin_root, "demo", ECHO_PLUGIN)
    (directory / "plugin.json").write_text(
        json.dumps({"name": "demo", "command": [sys.executable, "main.py"]}), encoding="utf-8"
    )
    assert plugins.discover_plugins() == []


def test_manifest_rejects_invalid_schema(plugin_root):
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"input_schema": {"type": "nope"}})
    assert plugins.discover_plugins() == []


def test_manifest_rejects_bad_command(plugin_root):
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"command": "python main.py"})
    assert plugins.discover_plugins() == []


def test_manifest_rejects_empty_command(plugin_root):
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"command": []})
    assert plugins.discover_plugins() == []


def test_manifest_rejects_env_field(plugin_root):
    """插件拿不到主进程环境变量是刻意的边界，清单里写 env 会被明确拒绝。"""
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"env": {"TOKEN": "x"}})
    assert plugins.discover_plugins() == []


def test_manifest_rejects_out_of_range_timeout(plugin_root):
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"timeout_seconds": 999})
    assert plugins.discover_plugins() == []


def test_duplicate_plugin_name_keeps_first(plugin_root):
    _write_plugin(plugin_root, "aaa", ECHO_PLUGIN, {"name": "demo"})
    _write_plugin(plugin_root, "bbb", ECHO_PLUGIN, {"name": "demo"})
    specs = plugins.discover_plugins()
    assert [spec.name for spec in specs] == ["demo"]
    assert specs[0].directory.name == "aaa"


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


def test_run_plugin_returns_result(echo_plugin):
    result = _run(plugins.run_plugin(_spec(), {"text": "hi"}, timeout=10))
    assert result == {"echo": "hi"}


def test_run_plugin_roundtrips_chinese(echo_plugin):
    """Windows 上控制台默认 GBK：插件的 stdout 必须是 UTF-8，否则中文变乱码。"""
    result = _run(plugins.run_plugin(_spec(), {"text": "你好世界"}, timeout=10))
    assert result == {"echo": "你好世界"}


def test_run_plugin_error_response_becomes_tool_failure(plugin_root):
    _write_plugin(plugin_root, "demo", FAILING_PLUGIN)
    with pytest.raises(AppError) as excinfo:
        _run(plugins.run_plugin(_spec(), {}, timeout=10))
    assert excinfo.value.code == ErrorCode.TOOL_EXECUTION_FAILED
    assert "故意的失败" in excinfo.value.message


def test_run_plugin_garbage_output_is_protocol_error(plugin_root):
    _write_plugin(plugin_root, "demo", GARBAGE_PLUGIN)
    with pytest.raises(AppError) as excinfo:
        _run(plugins.run_plugin(_spec(), {}, timeout=10))
    assert excinfo.value.code == ErrorCode.PLUGIN_ERROR


def test_run_plugin_multiple_lines_is_protocol_error(plugin_root):
    _write_plugin(plugin_root, "demo", MULTILINE_PLUGIN)
    with pytest.raises(AppError) as excinfo:
        _run(plugins.run_plugin(_spec(), {}, timeout=10))
    assert excinfo.value.code == ErrorCode.PLUGIN_ERROR


def test_run_plugin_nonzero_exit_is_reported(plugin_root):
    _write_plugin(plugin_root, "demo", CRASHING_PLUGIN)
    with pytest.raises(AppError) as excinfo:
        _run(plugins.run_plugin(_spec(), {}, timeout=10))
    assert excinfo.value.code == ErrorCode.PLUGIN_ERROR
    assert "boom" in excinfo.value.message


def test_run_plugin_timeout_is_killed(plugin_root):
    _write_plugin(plugin_root, "demo", SLOW_PLUGIN, {"timeout_seconds": 30})
    with pytest.raises(AppError) as excinfo:
        _run(plugins.run_plugin(_spec(), {}, timeout=0.5))
    assert excinfo.value.code == ErrorCode.TOOL_TIMEOUT


def test_plugin_process_does_not_inherit_environ(plugin_root, monkeypatch):
    """插件不该看到主进程的环境变量——数据库连接串与模型密钥不能漏出去。"""
    monkeypatch.setenv("OAK_TEST_SECRET", "super-secret")
    _write_plugin(plugin_root, "demo", ENV_PROBE_PLUGIN)
    result = _run(plugins.run_plugin(_spec(), {}, timeout=10))
    assert "OAK_TEST_SECRET" not in result["keys"]


def test_plugin_env_keeps_path(plugin_root, monkeypatch):
    """不给 PATH 的话插件根本起不来——只砍敏感变量，不是砍光。"""
    monkeypatch.setenv("OAK_TEST_SECRET", "super-secret")
    _write_plugin(plugin_root, "demo", ENV_PROBE_PLUGIN)
    result = _run(plugins.run_plugin(_spec(), {}, timeout=10))
    assert "PATH" in result["keys"]


# ---------------------------------------------------------------------------
# 执行器分支
# ---------------------------------------------------------------------------


def test_execute_tool_runs_plugin(echo_plugin):
    from app.models.entities import ToolDefinition

    tool = ToolDefinition(
        name="demo",
        execution_type="plugin",
        timeout_seconds=5,
        config={"plugin": "demo"},
    )
    assert _run(tool_executor.execute_tool(tool, {"text": "ok"})) == {"echo": "ok"}


def test_execute_tool_rejects_unknown_plugin(echo_plugin):
    from app.models.entities import ToolDefinition

    tool = ToolDefinition(
        name="demo",
        execution_type="plugin",
        timeout_seconds=5,
        config={"plugin": "nope"},
    )
    with pytest.raises(AppError) as excinfo:
        _run(tool_executor.execute_tool(tool, {}))
    assert excinfo.value.code == ErrorCode.TOOL_EXECUTION_FAILED


def test_execute_tool_requires_plugin_name(echo_plugin):
    from app.models.entities import ToolDefinition

    tool = ToolDefinition(name="demo", execution_type="plugin", timeout_seconds=5, config={})
    with pytest.raises(AppError) as excinfo:
        _run(tool_executor.execute_tool(tool, {}))
    assert excinfo.value.code == ErrorCode.TOOL_EXECUTION_FAILED


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_list_plugins_returns_discovered_plugins(client, echo_plugin):
    response = client.get("/api/v1/tools/plugins")
    assert response.status_code == 200
    items = response.json()
    assert [item["name"] for item in items] == ["demo"]
    assert items[0]["installed"] is False
    assert items[0]["input_schema"] == SCHEMA


def test_register_plugin_creates_tool_in_current_tenant(client, echo_plugin):
    response = client.post("/api/v1/tools/plugins/demo/register")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "demo"
    assert body["execution_type"] == "plugin"
    assert body["config"] == {"plugin": "demo", "version": "0.0.0"}
    assert body["read_only"] is True


def test_register_plugin_marks_installed(client, echo_plugin):
    client.post("/api/v1/tools/plugins/demo/register")
    items = client.get("/api/v1/tools/plugins").json()
    assert items[0]["installed"] is True


def test_register_plugin_twice_conflicts(client, echo_plugin):
    assert client.post("/api/v1/tools/plugins/demo/register").status_code == 201
    assert client.post("/api/v1/tools/plugins/demo/register").status_code == 409


def test_register_unknown_plugin_returns_404(client, echo_plugin):
    assert client.post("/api/v1/tools/plugins/nope/register").status_code == 404


def test_register_plugin_is_audited(client, echo_plugin):
    client.post("/api/v1/tools/plugins/demo/register")
    logs = client.get("/api/v1/audit-logs", params={"action": "tool.register"}).json()
    assert logs["total"] >= 1
    assert any(item["resource"] == "tool:demo" for item in logs["items"])


def test_register_plugin_requires_write_permission(client, echo_plugin, make_key):
    key = make_key("viewer")
    response = client.post(
        "/api/v1/tools/plugins/demo/register",
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 403


def test_list_plugins_requires_read_permission(client, echo_plugin, make_key):
    key = make_key("developer")
    response = client.get(
        "/api/v1/tools/plugins",
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 200


def test_create_tool_with_plugin_type_requires_existing_plugin(client, echo_plugin):
    response = client.post(
        "/api/v1/tools",
        json={"name": "manual", "execution_type": "plugin", "config": {"plugin": "nope"}},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_create_tool_with_plugin_type_accepts_known_plugin(client, echo_plugin):
    response = client.post(
        "/api/v1/tools",
        json={"name": "manual", "execution_type": "plugin", "config": {"plugin": "demo"}},
    )
    assert response.status_code == 201, response.text
    assert response.json()["config"] == {"plugin": "demo"}


# ---------------------------------------------------------------------------
# 治理链：插件不享受任何豁免
# ---------------------------------------------------------------------------


def _invoke(client, agent, tool_name, arguments):
    return client.post(
        f"/api/v1/agents/{agent['id']}/tools/{tool_name}/invoke",
        json={"arguments": arguments},
    )


def test_plugin_tool_is_denied_by_default(client, agent, echo_plugin):
    """注册 ≠ 有执行能力：没有 allow 规则时插件照样被策略拒绝。"""
    client.post("/api/v1/tools/plugins/demo/register")

    body = _invoke(client, agent, "demo", {"text": "hi"}).json()
    assert body["status"] == "denied"
    assert body["error_code"] == "policy_denied"


def test_restricted_agent_runs_compatible_plugin_only_in_executor(client, agent, plugin_root, monkeypatch):
    from types import SimpleNamespace

    from app.services.execution.executor_client import ExecutorClient
    from app.services.tooling.core import executor as tool_executor

    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"command": ["python", "main.py"]})
    monkeypatch.setattr(settings, "executor_enabled", True)
    monkeypatch.setattr(settings, "executor_sandbox_backend", "docker")
    monkeypatch.setattr(settings, "executor_network_mode", "none")
    workspaces = []

    async def run_in_sandbox(self, **kwargs):
        workspace = kwargs["workspace_dir"]
        workspaces.append(workspace)
        assert (workspace / "plugin.py").read_text(encoding="utf-8") == ECHO_PLUGIN
        assert json.loads((workspace / "request.json").read_text(encoding="utf-8")) == {
            "arguments": {"text": "hi"},
        }
        assert not kwargs.get("inputs")
        assert kwargs["require_offline"] is True
        return SimpleNamespace(
            status="succeeded",
            exit_code=0,
            stdout_binary=False,
            stdout_truncated=False,
            stdout='{"ok":true,"result":{"text":"hi"}}',
            stderr="",
        )

    async def no_host_execution(*args, **kwargs):
        pytest.fail("Restricted plugin was dispatched to the host")

    monkeypatch.setattr(ExecutorClient, "run", run_in_sandbox)
    monkeypatch.setattr(tool_executor, "run_plugin", no_host_execution)
    assert client.patch(f"/api/v1/agents/{agent['id']}", json={"directory_guard_enabled": True}).status_code == 200
    assert client.post("/api/v1/tools/plugins/demo/register").status_code == 201
    assert (
        client.post(
            "/api/v1/policy-rules",
            json={
                "agent_id": agent["id"],
                "tool_name": "demo",
                "effect": "allow",
            },
        ).status_code
        == 201
    )

    assert _invoke(client, agent, "demo", {"text": "hi"}).json()["result"] == {"text": "hi"}
    assert len(workspaces) == 1 and not workspaces[0].exists()

    monkeypatch.setattr(settings, "executor_network_mode", "allowlist")
    assert _invoke(client, agent, "demo", {"text": "hi"}).json()["error_code"] == "policy_denied"


def test_plugin_tool_runs_after_allow_rule(client, agent, echo_plugin):
    client.post("/api/v1/tools/plugins/demo/register")
    client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "demo",
            "effect": "allow",
        },
    )

    body = _invoke(client, agent, "demo", {"text": "hi"}).json()
    assert body["status"] == "succeeded"
    assert body["result"] == {"echo": "hi"}


def test_plugin_tool_validates_arguments(client, agent, echo_plugin):
    client.post("/api/v1/tools/plugins/demo/register")
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "demo", "effect": "allow"},
    )

    body = _invoke(client, agent, "demo", {"text": 123}).json()
    assert body["status"] == "denied"
    assert body["error_code"] == "tool_arguments_invalid"


def test_plugin_tool_invocation_is_recorded(client, agent, echo_plugin):
    client.post("/api/v1/tools/plugins/demo/register")
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "demo", "effect": "allow"},
    )

    body = _invoke(client, agent, "demo", {"text": "hi"}).json()
    invocations = client.get("/api/v1/tool-invocations", params={"run_id": body["run_id"]}).json()
    assert invocations["total"] == 1
    assert invocations["items"][0]["tool_name"] == "demo"
    assert invocations["items"][0]["status"] == "succeeded"


def test_plugin_tool_denied_call_is_audited(client, agent, echo_plugin):
    client.post("/api/v1/tools/plugins/demo/register")
    _invoke(client, agent, "demo", {"text": "hi"})

    logs = client.get("/api/v1/audit-logs", params={"action": "tool.invoke"}).json()
    assert logs["total"] >= 1
    assert any(item["decision"] == "deny" for item in logs["items"])


def test_plugin_tool_can_require_approval(client, agent, plugin_root):
    _write_plugin(plugin_root, "demo", ECHO_PLUGIN, {"requires_approval": True})
    client.post("/api/v1/tools/plugins/demo/register")
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "demo", "effect": "allow"},
    )

    body = _invoke(client, agent, "demo", {"text": "hi"}).json()
    assert body["status"] == "pending_approval"
    # 直接调用工具的接口不返回 approval_id（契约里也没有这个字段），
    # 待审批项统一从 /approvals 取。
    approvals = client.get("/api/v1/approvals", params={"status": "pending"}).json()
    assert approvals["total"] == 1
    assert approvals["items"][0]["tool_name"] == "demo"
