"""Secret 管理与运行时替换（V0.4）。

四条不变量：

1. **没配密钥就不许写**（503），绝不降级成明文；
2. **接口永远拿不到明文**——只有工具执行前的一刻才解密；
3. **落库的是模板**：`tool_invocations.arguments` 里不会出现明文；
4. **未绑定的 secret 用不了**：模型不能自己决定拿哪份凭据。
"""

from __future__ import annotations

import base64

from app.core.config import settings
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.model_providers.model_gateway import ModelReply, StreamDone, ToolCall

KEY = base64.b64encode(b"k" * 32).decode()


class _ScriptedProvider:
    def __init__(self, replies: list[ModelReply]) -> None:
        self._replies = list(replies)

    async def generate(self, *, model, messages, tools=None):
        return self._replies.pop(0)

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))


def _use(monkeypatch, provider: _ScriptedProvider) -> None:
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)


def _configure(monkeypatch) -> None:
    monkeypatch.setattr(settings, "secrets_key", KEY)


def _create(client, name: str, value: str):
    return client.post("/api/v1/secrets", json={"name": name, "value": value})


def _bind(client, agent_id: str, names: list[str]):
    return client.patch(f"/api/v1/agents/{agent_id}", json={"secret_names": names})


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------


def test_writing_secrets_without_a_key_is_refused(client, monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", "")
    response = _create(client, "TOKEN", "s3cret")
    assert response.status_code == 503
    assert "SECRETS_KEY" in response.json()["error"]["message"]


def test_secrets_are_write_only(client, monkeypatch):
    _configure(monkeypatch)
    created = _create(client, "GITHUB_TOKEN", "ghp_example")
    assert created.status_code == 201, created.text

    body = created.json()
    assert body["name"] == "GITHUB_TOKEN"
    assert body["key_version"] == 1
    # 返回体里没有值，也没有密文
    assert "value" not in body
    assert "ciphertext" not in body

    listed = client.get("/api/v1/secrets")
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json()] == ["GITHUB_TOKEN"]
    raw = listed.text
    assert "ghp_example" not in raw


def test_rewriting_a_secret_rotates_it(client, monkeypatch):
    _configure(monkeypatch)
    _create(client, "TOKEN", "v1")
    second = _create(client, "TOKEN", "v2")
    assert second.status_code == 201
    assert second.json()["key_version"] == 2

    listed = client.get("/api/v1/secrets").json()
    assert len(listed) == 1


def test_delete_secret(client, monkeypatch):
    _configure(monkeypatch)
    created = _create(client, "TOKEN", "v1").json()
    response = client.delete(f"/api/v1/secrets/{created['id']}")
    assert response.status_code == 204
    assert client.get("/api/v1/secrets").json() == []


def test_only_admin_can_write_secrets(client, monkeypatch, make_key):
    _configure(monkeypatch)
    for role in ("viewer", "developer"):
        key = make_key(role)
        response = client.post(
            "/api/v1/secrets",
            json={"name": f"T-{role}", "value": "x"},
            headers={"Authorization": f"Bearer {key}"},
        )
        assert response.status_code == 403, role


def test_secrets_are_tenant_scoped(client, monkeypatch, tenant_key):
    _configure(monkeypatch)
    _create(client, "TOKEN", "v1")
    other = tenant_key("tenant-b")
    headers = {"Authorization": f"Bearer {other}"}
    assert client.get("/api/v1/secrets", headers=headers).json() == []


# ---------------------------------------------------------------------------
# Agent 绑定
# ---------------------------------------------------------------------------


def test_agent_must_bind_existing_secrets(client, agent, monkeypatch):
    _configure(monkeypatch)
    rejected = _bind(client, agent["id"], ["MISSING"])
    assert rejected.status_code == 422
    assert "MISSING" in rejected.json()["error"]["message"]

    _create(client, "TOKEN", "v1")
    accepted = _bind(client, agent["id"], ["TOKEN"])
    assert accepted.status_code == 200
    assert accepted.json()["secret_names"] == ["TOKEN"]


# ---------------------------------------------------------------------------
# 运行时替换
# ---------------------------------------------------------------------------


def _echo_call(text: str) -> ModelReply:
    return ModelReply(
        text="",
        tool_calls=(ToolCall(id="c1", name="echo", arguments={"text": text}),),
    )


def test_placeholder_is_resolved_at_execution_but_templates_are_stored(
    client, conversation, allow_echo, monkeypatch
):
    _configure(monkeypatch)
    _create(client, "TOKEN", "ghp_example")
    _bind(client, conversation["agent_id"], ["TOKEN"])
    _use(monkeypatch, _ScriptedProvider([_echo_call("Bearer {{secret:TOKEN}}"), ModelReply(text="完成")]))

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "调用一次"},
    )
    assert response.status_code == 200, response.text

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": response.json()["run_id"]}).json()
    record = invocations["items"][0]
    # 工具拿到的是明文
    assert record["result"] == {"text": "Bearer ghp_example"}
    # 库里存的是模板：明文不落库
    assert record["arguments"] == {"text": "Bearer {{secret:TOKEN}}"}


def test_unbound_secret_is_denied(client, conversation, allow_echo, monkeypatch):
    _configure(monkeypatch)
    _create(client, "TOKEN", "ghp_example")
    # 故意不绑定
    _use(monkeypatch, _ScriptedProvider([_echo_call("{{secret:TOKEN}}"), ModelReply(text="完成")]))

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "调用一次"},
    )
    assert response.status_code == 200

    invocations = client.get("/api/v1/tool-invocations", params={"run_id": response.json()["run_id"]}).json()
    record = invocations["items"][0]
    assert record["status"] == "denied"
    assert record["error_code"] == "secret_forbidden"
    assert "ghp_example" not in str(record)


def test_missing_bound_secret_is_denied_not_leaked(client, conversation, allow_echo, monkeypatch):
    _configure(monkeypatch)
    created = _create(client, "TOKEN", "ghp_example").json()
    _bind(client, conversation["agent_id"], ["TOKEN"])
    client.delete(f"/api/v1/secrets/{created['id']}")
    _use(monkeypatch, _ScriptedProvider([_echo_call("{{secret:TOKEN}}"), ModelReply(text="完成")]))

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "调用一次"},
    )
    invocations = client.get("/api/v1/tool-invocations", params={"run_id": response.json()["run_id"]}).json()
    record = invocations["items"][0]
    assert record["error_code"] == "secret_forbidden"


def test_audit_records_secret_use_without_values(client, conversation, allow_echo, monkeypatch):
    _configure(monkeypatch)
    _create(client, "TOKEN", "ghp_example")
    _bind(client, conversation["agent_id"], ["TOKEN"])
    _use(monkeypatch, _ScriptedProvider([_echo_call("{{secret:TOKEN}}"), ModelReply(text="完成")]))
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "调用一次"},
    )

    audit = client.get("/api/v1/audit-logs", params={"limit": 100}).json()
    entries = [item for item in audit["items"] if item["action"] == "secret.use"]
    assert entries, "应当记录一条 secret.use 审计"
    assert "ghp_example" not in str(entries)
    assert "TOKEN" in str(entries)
