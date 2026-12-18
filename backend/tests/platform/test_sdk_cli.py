"""Python SDK 与 CLI（V0.4）。

SDK 只依赖标准库；传输层可注入，所以这些用例不碰网络。
CLI 用例注入假 client，断言「命令解析 → 调用哪个方法 → 输出什么」。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

SDK_ROOT = Path(__file__).resolve().parents[3] / "sdk" / "python"
if str(SDK_ROOT) not in sys.path:
    sys.path.insert(0, str(SDK_ROOT))

from agent_platform import cli, prism_cli  # noqa: E402
from agent_platform.client import ApiError, Client  # noqa: E402
from agent_platform.lifecycle import (  # noqa: E402
    backend_command,
    backup_sqlite,
    init_config,
    load_config,
)


class FakeTransport:
    """记录请求并按脚本返回 (status, body)。"""

    def __init__(self, responses: list[tuple[int, dict | None]] | None = None) -> None:
        self.calls: list[dict] = []
        self._responses = list(responses or [])

    def __call__(self, method, url, headers, body):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
        if not self._responses:
            return 200, b"{}"
        status, payload = self._responses.pop(0)
        return status, b"" if payload is None else json.dumps(payload).encode()


def test_client_sends_bearer_token_and_parses_json():
    transport = FakeTransport([(200, {"items": [{"id": "a1"}], "total": 1})])
    client = Client("http://api.test/api/v1", "oak_test", transport=transport)

    page = client.list_agents()

    assert page["total"] == 1
    call = transport.calls[0]
    assert call["url"] == "http://api.test/api/v1/agents?offset=0&limit=50"
    assert call["headers"]["Authorization"] == "Bearer oak_test"


def test_client_maps_error_envelope():
    transport = FakeTransport(
        [
            (
                403,
                {
                    "error": {
                        "code": "policy_denied",
                        "message": "策略拒绝该工具调用",
                        "request_id": "req_1",
                        "details": {"reason": "no rule"},
                    }
                },
            )
        ]
    )
    client = Client("http://api.test/api/v1", "k", transport=transport)

    with pytest.raises(ApiError) as caught:
        client.get_agent("a1")

    assert caught.value.status == 403
    assert caught.value.code == "policy_denied"
    assert caught.value.request_id == "req_1"
    assert caught.value.details == {"reason": "no rule"}


def test_client_returns_none_for_204():
    transport = FakeTransport([(204, None)])
    client = Client("http://api.test/api/v1", "k", transport=transport)

    assert client.delete_secret("s1") is None


def test_create_agent_only_sends_given_fields():
    transport = FakeTransport([(201, {"id": "a1", "name": "demo"})])
    client = Client("http://api.test/api/v1", "k", transport=transport)

    client.create_agent("demo", model="gpt-4o-mini")

    body = json.loads(transport.calls[0]["body"])
    assert body == {"name": "demo", "model": "gpt-4o-mini"}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def health(self):
        self.calls.append(("health",))
        return {"status": "ok"}

    def list_agents(self):
        self.calls.append(("list_agents",))
        return {"items": [{"id": "a1", "name": "demo", "model": "mock"}], "total": 1}

    def create_conversation(self, agent_id, *, title="New conversation", mode=None):
        self.calls.append(("create_conversation", agent_id, mode))
        return {"id": "c1"}

    def send_message(self, conversation_id, content):
        self.calls.append(("send_message", conversation_id, content))
        return {"assistant_message": {"content": "hi"}}

    def list_secrets(self):
        self.calls.append(("list_secrets",))
        return [{"id": "s1", "name": "TOKEN", "key_version": 2, "updated_at": "2026-01-01"}]

    def put_secret(self, name, value):
        self.calls.append(("put_secret", name, value))
        return {"id": "s2", "name": name, "key_version": 1}

    def enabled_models(self):
        self.calls.append(("enabled_models",))
        return ["openai/gpt-5", "anthropic/claude"]

    def save_model_provider(self, provider_id, **payload):
        self.calls.append(("save_model_provider", provider_id, payload))
        return {"id": provider_id, **payload, "has_key": bool(payload.get("api_key"))}

    def list_skills(self, *, limit=50):
        self.calls.append(("list_skills", limit))
        return {
            "items": [{"id": "s1", "name": "review", "enabled": True, "package_source": ""}],
            "total": 1,
        }

    def create_skill(self, name, instructions, **payload):
        self.calls.append(("create_skill", name, instructions, payload))
        return {"id": "s1", "name": name, "instructions": instructions, **payload}

    def update_skill(self, skill_id, patch):
        self.calls.append(("update_skill", skill_id, patch))
        return {"id": skill_id, **patch}


def _run(argv, client):
    printed: list[str] = []
    code = cli.run(argv, client=client, out=printed.append)
    return code, "\n".join(printed)


def test_cli_agents_list_prints_a_table():
    fake = FakeClient()
    code, output = _run(["agents", "list"], fake)

    assert code == 0
    assert fake.calls == [("list_agents",)]
    assert "name" in output and "demo" in output


def test_cli_chat_send_creates_a_conversation_when_missing():
    fake = FakeClient()
    code, output = _run(["chat", "send", "--agent", "a1", "--message", "你好", "--mode", "plan"], fake)

    assert code == 0
    assert fake.calls == [
        ("create_conversation", "a1", "plan"),
        ("send_message", "c1", "你好"),
    ]
    assert "hi" in output


def test_cli_chat_send_reuses_given_conversation():
    fake = FakeClient()
    _run(["chat", "send", "--agent", "a1", "--message", "hi", "--conversation", "c9"], fake)

    assert fake.calls == [("send_message", "c9", "hi")]


def test_cli_secrets_put_takes_the_value_from_the_flag():
    fake = FakeClient()
    code, output = _run(["secrets", "put", "TOKEN", "--value", "v1"], fake)

    assert code == 0
    assert fake.calls == [("put_secret", "TOKEN", "v1")]
    assert '"key_version": 1' in output


def test_cli_secrets_list_hides_values():
    fake = FakeClient()
    _, output = _run(["secrets", "list"], fake)

    assert "TOKEN" in output
    assert "key_version" in output


def test_cli_models_list_uses_enabled_catalog():
    fake = FakeClient()
    code, output = _run(["models", "list"], fake)

    assert code == 0
    assert fake.calls == [("enabled_models",)]
    assert "openai/gpt-5" in output


def test_cli_models_provider_set_forwards_configuration():
    fake = FakeClient()
    code, _ = _run(
        [
            "models",
            "provider-set",
            "openai",
            "--name",
            "OpenAI",
            "--base-url",
            "https://api.openai.com/v1",
            "--api-key",
            "secret",
            "--enabled",
            "--models",
            "gpt-5",
        ],
        fake,
    )

    assert code == 0
    assert fake.calls == [
        (
            "save_model_provider",
            "openai",
            {
                "name": "OpenAI",
                "base_url": "https://api.openai.com/v1",
                "api_key": "secret",
                "enabled": True,
                "models": ["gpt-5"],
            },
        )
    ]


def test_cli_skills_create_and_disable():
    fake = FakeClient()

    create_code, _ = _run(
        ["skills", "create", "--name", "review", "--instructions", "Review carefully"], fake
    )
    disable_code, _ = _run(["skills", "disable", "s1"], fake)

    assert create_code == disable_code == 0
    assert fake.calls == [
        (
            "create_skill",
            "review",
            "Review carefully",
            {"description": "", "enabled": True},
        ),
        ("update_skill", "s1", {"enabled": False}),
    ]


def test_client_model_and_skill_methods_match_api_contract():
    transport = FakeTransport(
        [
            (200, {"models": ["gpt-5"]}),
            (201, {"id": "s1", "name": "review"}),
        ]
    )
    client = Client("http://api.test/api/v1", "k", transport=transport)

    assert client.enabled_models() == ["gpt-5"]
    client.create_skill("review", "Review carefully", enabled=False)

    assert transport.calls[0]["url"].endswith("/models/enabled")
    assert json.loads(transport.calls[1]["body"]) == {
        "name": "review",
        "description": "",
        "instructions": "Review carefully",
        "enabled": False,
    }


def test_cli_reports_api_errors_as_exit_code_1():
    class Failing(FakeClient):
        def list_agents(self):
            raise ApiError(403, "无权限", code="forbidden")

    code, _ = _run(["agents", "list"], Failing())
    assert code == 1


# ---------------------------------------------------------------------------
# 统一 prism CLI
# ---------------------------------------------------------------------------


def test_prism_init_creates_private_runtime_config(tmp_path, monkeypatch):
    home = tmp_path / "prism-home"
    source = Path(__file__).resolve().parents[3]
    monkeypatch.setenv("PRISM_HOME", str(home))

    config, path = init_config(source_root=source)

    assert path == home / "config.json"
    assert config.source_root == str(source)
    assert config.database_url.endswith("/data/prism.db")
    assert config.api_key.startswith("oak_")
    assert load_config(home) == config
    assert (home / "backups").is_dir()


def test_prism_backend_command_reuses_source_and_runtime_config(tmp_path, monkeypatch):
    home = tmp_path / "home"
    source = Path(__file__).resolve().parents[3]
    monkeypatch.setenv("PRISM_HOME", str(home))
    config, _ = init_config(source_root=source, port=8123)

    command, cwd, env = backend_command(config)

    assert command[-4:] == ["--host", "127.0.0.1", "--port", "8123"]
    assert cwd == source / "backend"
    assert env["DATABASE_URL"] == config.database_url
    assert env["BOOTSTRAP_ADMIN_API_KEY"] == config.api_key


def test_prism_backup_uses_sqlite_online_backup(tmp_path, monkeypatch):
    home = tmp_path / "home"
    source = Path(__file__).resolve().parents[3]
    monkeypatch.setenv("PRISM_HOME", str(home))
    config, _ = init_config(source_root=source)
    db_path = Path(config.database_url.removeprefix("sqlite:///"))
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE demo (value TEXT)")
        connection.execute("INSERT INTO demo VALUES ('kept')")

    backup = backup_sqlite(config, reason="test")

    assert backup is not None and backup.is_file()
    with sqlite3.connect(backup) as connection:
        assert connection.execute("SELECT value FROM demo").fetchone() == ("kept",)


def test_prism_delegates_resource_commands_to_existing_cli(monkeypatch):
    calls = []
    monkeypatch.setattr(prism_cli, "load_config", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(prism_cli.remote_cli, "run", lambda argv, **kwargs: calls.append(argv) or 0)

    assert prism_cli.run(["agent", "list"]) == 0
    assert calls == [["agents", "list"]]


def test_prism_accepts_singular_model_and_skill_aliases(monkeypatch):
    calls = []
    monkeypatch.setattr(prism_cli, "load_config", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(prism_cli.remote_cli, "run", lambda argv, **kwargs: calls.append(argv) or 0)

    assert prism_cli.run(["model", "list"]) == 0
    assert prism_cli.run(["skill", "list"]) == 0
    assert calls == [["models", "list"], ["skills", "list"]]


def test_prism_service_dry_run_does_not_write_definition(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    output = []

    assert prism_cli.run(["service", "install", "--dry-run"], out=output.append) == 0
    assert output
    assert not (tmp_path / ".config/systemd/user/prism.service").exists()


# ---------------------------------------------------------------------------
# 工作流：SDK
# ---------------------------------------------------------------------------

YAML_SPEC = """
name: 示例
nodes:
  - {id: a, kind: noop}
"""


def test_client_creates_workflow_with_raw_text_spec():
    """SDK 不解析 YAML：把文本原样发给服务端，校验只有服务端一份实现。"""
    transport = FakeTransport([(201, {"id": "w1", "version": 1})])
    client = Client("http://api.test/api/v1", "k", transport=transport)

    client.create_workflow("示例", YAML_SPEC, description="demo")

    call = transport.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://api.test/api/v1/workflow-definitions"
    body = json.loads(call["body"])
    assert body["spec"] == YAML_SPEC
    assert body["name"] == "示例"
    assert body["enabled"] is True


def test_client_runs_and_approves_workflow_executions():
    transport = FakeTransport(
        [
            (202, {"id": "e1", "status": "pending"}),
            (200, {"id": "e1", "status": "succeeded"}),
        ]
    )
    client = Client("http://api.test/api/v1", "k", transport=transport)

    client.run_workflow("w1", {"topic": "周报"})
    client.approve_workflow_execution("e1", approved=False, reason="数据不对", token="t1")

    run_call, approve_call = transport.calls
    assert run_call["url"] == "http://api.test/api/v1/workflow-definitions/w1/runs"
    assert json.loads(run_call["body"]) == {"input": {"topic": "周报"}}
    assert approve_call["url"] == "http://api.test/api/v1/workflow-executions/e1/approve"
    assert json.loads(approve_call["body"]) == {
        "approved": False,
        "reason": "数据不对",
        "token": "t1",
    }


# ---------------------------------------------------------------------------
# 工作流：CLI
# ---------------------------------------------------------------------------


class WorkflowClient(FakeClient):
    def __init__(self, status: str = "succeeded") -> None:
        super().__init__()
        self.status = status

    def list_workflows(self):
        self.calls.append(("list_workflows",))
        return {"items": [{"id": "w1", "name": "示例", "version": 2, "updated_at": "2026-01-01"}]}

    def create_workflow(self, name, spec, *, description=None, enabled=True):
        self.calls.append(("create_workflow", name, spec, description))
        return {"id": "w1", "name": name, "version": 1}

    def validate_workflow(self, spec):
        self.calls.append(("validate_workflow", spec))
        return {"valid": True, "node_count": 2, "edge_count": 1, "mermaid": "flowchart TD"}

    def workflow_diagram(self, workflow_id):
        self.calls.append(("workflow_diagram", workflow_id))
        return {"mermaid": "flowchart TD\n    n_a --> n_b"}

    def run_workflow(self, workflow_id, input=None):
        self.calls.append(("run_workflow", workflow_id, input))
        return {"id": "e1", "status": "pending"}

    def get_workflow_execution(self, execution_id):
        self.calls.append(("get_workflow_execution", execution_id))
        return {"id": execution_id, "status": self.status, "step": 3}

    def approve_workflow_execution(self, execution_id, *, approved, reason=None, token=None):
        self.calls.append(("approve", execution_id, approved, reason, token))
        return {"id": execution_id, "status": "succeeded"}

    def resume_workflow_execution(self, execution_id):
        self.calls.append(("resume", execution_id))
        return {"id": execution_id, "status": "succeeded"}


def test_cli_workflow_list_prints_versions():
    code, output = _run(["workflow", "list"], WorkflowClient())
    assert code == 0
    assert "version" in output and "示例" in output


def test_cli_workflow_create_reads_the_file(tmp_path):
    spec_file = tmp_path / "spec.yaml"
    spec_file.write_text(YAML_SPEC, encoding="utf-8")
    fake = WorkflowClient()

    code, _ = _run(["workflow", "create", "--name", "示例", "--file", str(spec_file)], fake)

    assert code == 0
    assert fake.calls[0][0] == "create_workflow"
    assert fake.calls[0][2] == YAML_SPEC


def test_cli_workflow_validate_reports_counts(tmp_path):
    spec_file = tmp_path / "spec.json"
    spec_file.write_text('{"nodes": []}', encoding="utf-8")
    code, output = _run(["workflow", "validate", "--file", str(spec_file)], WorkflowClient())
    assert code == 0
    assert "nodes=2 edges=1" in output


def test_cli_workflow_run_waits_and_reports_failure():
    fake = WorkflowClient(status="failed")
    code, output = _run(["workflow", "run", "w1", "--input", '{"a": 1}', "--wait"], fake)
    assert code == 1
    assert '"failed"' in output
    assert ("run_workflow", "w1", {"a": 1}) in fake.calls


def test_cli_workflow_run_rejects_bad_input_json():
    code, _ = _run(["workflow", "run", "w1", "--input", "{oops"], WorkflowClient())
    assert code == 2


def test_cli_workflow_approve_reject_flag():
    fake = WorkflowClient()
    code, output = _run(["workflow", "approve", "e1", "--reject", "--reason", "不行", "--token", "t9"], fake)
    assert code == 0
    assert ("approve", "e1", False, "不行", "t9") in fake.calls
    assert "succeeded" in output


def test_cli_workflow_diagram_prints_mermaid():
    code, output = _run(["workflow", "diagram", "w1"], WorkflowClient())
    assert code == 0
    assert output.startswith("flowchart TD")


# ---------------------------------------------------------------------------
# 连接器（P2）
# ---------------------------------------------------------------------------


def test_client_connector_paths():
    transport = FakeTransport(
        [
            (200, {"connectors": [{"kind": "github"}]}),
            (200, {"id": "i1", "status": "connected"}),
            (200, {"ok": True}),
            (200, {"registered": [], "skipped": []}),
            (200, {"url": "https://idp.test/authorize?x=1"}),
        ]
    )
    client = Client("http://api.test/api/v1", "k", transport=transport)

    assert client.list_connectors()[0]["kind"] == "github"
    client.create_connector_instance("github", name="mine", credentials={"token": "t"}, allowed_tools=["search"])
    client.test_connector_instance("i1")
    client.sync_connector_tools("i1")
    assert client.connector_oauth_url("notion", "i2")["url"].startswith("https://idp.test")

    assert transport.calls[0]["url"] == "http://api.test/api/v1/connectors/catalog"
    assert transport.calls[1]["url"] == "http://api.test/api/v1/connector-instances"
    body = json.loads(transport.calls[1]["body"])
    assert body["allowed_tools"] == ["search"]
    assert transport.calls[2]["url"].endswith("/connector-instances/i1/test")
    assert transport.calls[3]["url"].endswith("/connector-instances/i1/sync-tools")
    assert "as_json=true" in transport.calls[4]["url"]


class _ConnectorFake:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def list_connectors(self):
        self.calls.append(("list_connectors",))
        return [{"kind": "github", "name": "GitHub", "auth_kind": "personal_token", "category": "code"}]

    def list_connector_instances(self):
        self.calls.append(("list_connector_instances",))
        return [{"id": "i1", "kind": "github", "name": "mine", "scope": "personal", "status": "connected"}]

    def create_connector_instance(self, kind, **kwargs):
        self.calls.append(("create_connector_instance", kind, kwargs))
        return {"id": "i2", "kind": kind, "status": "needs_auth"}

    def delete_connector_instance(self, instance_id):
        self.calls.append(("delete", instance_id))

    def test_connector_instance(self, instance_id):
        self.calls.append(("test", instance_id))
        return {"ok": True, "tool_count": 3}

    def sync_connector_tools(self, instance_id):
        self.calls.append(("sync", instance_id))
        return {"registered": [{"name": "a"}], "skipped": []}

    def connector_oauth_url(self, kind, instance_id):
        self.calls.append(("oauth", kind, instance_id))
        return {"url": "https://idp.test/authorize"}


def test_cli_connectors_catalog_prints_a_table():
    fake = _ConnectorFake()
    code, output = _run(["connectors", "catalog"], fake)
    assert code == 0
    assert fake.calls == [("list_connectors",)]
    assert "github" in output


def test_cli_connectors_create_passes_allowlists_and_hints_oauth():
    fake = _ConnectorFake()
    code, output = _run(
        ["connectors", "create", "notion", "--scope", "tenant", "--allowed-tools", "read_page"],
        fake,
    )
    assert code == 0
    _name, kind, kwargs = fake.calls[0]
    assert kind == "notion"
    assert kwargs["scope"] == "tenant"
    assert kwargs["allowed_tools"] == ["read_page"]
    assert "authorize" in output


def test_cli_connectors_authorize_prints_url():
    fake = _ConnectorFake()
    code, output = _run(["connectors", "authorize", "notion", "i2"], fake)
    assert code == 0
    assert output.strip() == "https://idp.test/authorize"


def test_cli_connectors_sync_reports_counts():
    fake = _ConnectorFake()
    code, output = _run(["connectors", "sync", "i1"], fake)
    assert code == 0
    assert "registered=1" in output


def _bridge_client(transport):
    return Client("http://api.test/api/v1", "oak_test", transport=transport)


def test_cli_bridge_connect_posts_pairing_key():
    transport = FakeTransport([(201, {"connection_id": "c1", "connected": True})])
    code, output = _run(
        ["bridge", "connect", "--base-url", "https://peer", "--api-key", "oak_peer", "--name", "p"],
        _bridge_client(transport),
    )
    assert code == 0
    call = transport.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/bridge/connections")
    assert json.loads(call["body"]) == {
        "name": "p",
        "base_url": "https://peer",
        "api_key": "oak_peer",
    }
    assert "c1" in output


def test_cli_bridge_agents_flattens_remote_groups():
    transport = FakeTransport(
        [
            (
                200,
                [
                    {
                        "connection_id": "c1",
                        "connection_name": "peer",
                        "connected": True,
                        "agents": [{"id": "bridge:c1:a1", "name": "A", "model": "m"}],
                    }
                ],
            )
        ]
    )
    code, output = _run(["bridge", "agents"], _bridge_client(transport))
    assert code == 0
    assert "bridge:c1:a1" in output


def test_cli_bridge_approve_posts_reason():
    transport = FakeTransport([(200, {"status": "approved"})])
    code, output = _run(["bridge", "approve", "c1", "ap1", "--reason", "ok"], _bridge_client(transport))
    assert code == 0
    call = transport.calls[0]
    assert call["url"].endswith("/bridge/connections/c1/approvals/ap1/approve")
    assert json.loads(call["body"]) == {"reason": "ok"}


def test_cli_bridge_reject_uses_reject_action():
    transport = FakeTransport([(200, {"status": "rejected"})])
    code, _ = _run(["bridge", "reject", "c1", "ap1"], _bridge_client(transport))
    assert code == 0
    assert transport.calls[0]["url"].endswith("/approvals/ap1/reject")
