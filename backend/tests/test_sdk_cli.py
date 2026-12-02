"""Python SDK 与 CLI（V0.4）。

SDK 只依赖标准库；传输层可注入，所以这些用例不碰网络。
CLI 用例注入假 client，断言「命令解析 → 调用哪个方法 → 输出什么」。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SDK_ROOT = Path(__file__).resolve().parents[2] / "sdk" / "python"
if str(SDK_ROOT) not in sys.path:
    sys.path.insert(0, str(SDK_ROOT))

from agent_platform import cli  # noqa: E402
from agent_platform.client import ApiError, Client  # noqa: E402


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
        [(403, {"error": {"code": "policy_denied", "message": "策略拒绝该工具调用",
                          "request_id": "req_1", "details": {"reason": "no rule"}}})]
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
    code, output = _run(
        ["chat", "send", "--agent", "a1", "--message", "你好", "--mode", "plan"], fake
    )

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


def test_cli_reports_api_errors_as_exit_code_1():
    class Failing(FakeClient):
        def list_agents(self):
            raise ApiError(403, "无权限", code="forbidden")

    code, _ = _run(["agents", "list"], Failing())
    assert code == 1
