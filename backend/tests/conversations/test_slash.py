"""斜杠命令：命令目录、解析、只读命令的执行与边界。"""

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Conversation, Message
from app.services.conversations import slash as slash_service


def _catalog(client) -> list[dict]:
    response = client.get("/api/v1/slash/commands")
    assert response.status_code == 200, response.text
    return response.json()["commands"]


def _execute(client, command, conversation_id=None, args=""):
    return client.post(
        "/api/v1/slash/execute",
        json={
            "command": command,
            "args": args,
            "conversation_id": conversation_id,
        },
    )


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------


def test_catalog_lists_commands(client):
    commands = _catalog(client)
    names = [item["name"] for item in commands]
    assert "help" in names
    assert "status" in names
    assert "memory" in names


def test_every_command_is_fully_described(client):
    """每条命令都得说清楚用法、说明与执行位置。

    少一个字段，前端就没法渲染菜单，`/help` 也没法解释。
    """
    for item in _catalog(client):
        assert item["command"].startswith("/"), item
        assert item["usage"].startswith("/"), item
        assert item["description"], item
        assert item["category"], item
        assert item["action"] in {"client", "server"}, item
        assert item["handler"], item


def test_catalog_marks_client_and_server_actions(client):
    actions = {item["name"]: item["action"] for item in _catalog(client)}
    assert actions["help"] == "client"
    assert actions["new"] == "client"
    assert actions["status"] == "server"
    assert actions["memory"] == "server"


def test_catalog_does_not_repeat_aliases(client):
    names = [item["name"] for item in _catalog(client)]
    assert len(names) == len(set(names)), names


def test_alias_resolves_to_the_same_command(client):
    assert slash_service.spec_for("ask").name == "mode"
    assert slash_service.spec_for("/plan").name == "mode"
    assert slash_service.spec_for("MODE").name == "mode"
    assert slash_service.spec_for("nope") is None


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hello",
        "/usr/bin/env",
        "/hepl",  # 拼错：不能当成命令
        "  /hepl  ",
    ],
)
def test_unknown_input_is_not_a_command(text):
    assert slash_service.parse(text) == (None, "")


def test_parse_extracts_command_and_arguments():
    spec, args = slash_service.parse("/mode plan")
    assert spec is not None
    assert spec.name == "mode"
    assert args == "plan"


def test_parse_accepts_alias():
    spec, args = slash_service.parse("/ask")
    assert spec is not None
    assert spec.name == "mode"
    assert args == ""


def test_command_without_slash_is_not_parsed():
    assert slash_service.parse("mode plan") == (None, "")


# ---------------------------------------------------------------------------
# 执行：边界
# ---------------------------------------------------------------------------


def test_execute_unknown_command_returns_404(client):
    response = _execute(client, "nope")
    assert response.status_code == 404
    assert "未知命令" in response.json()["error"]["message"]


def test_execute_client_command_is_rejected(client, conversation):
    """客户端命令不走服务端。

    否则同一件事就有两套语义——斜杠接口改状态、REST 接口也改状态，
    迟早对不上。
    """
    response = _execute(client, "new", conversation["id"])
    assert response.status_code == 422
    assert response.json()["error"]["details"]["action"] == "client"


def test_execute_without_conversation_returns_422(client):
    response = _execute(client, "status")
    assert response.status_code == 422
    assert "会话" in response.json()["error"]["message"]


def test_execute_missing_conversation_returns_404(client):
    response = _execute(client, "status", "missing-id")
    assert response.status_code == 404


def test_execute_is_allowed_for_read_only_role(client, make_key, conversation):
    """只读命令用 read 权限就够——它不改任何东西。"""
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/slash/execute",
        json={"command": "status", "conversation_id": conversation["id"]},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# 执行：/status
# ---------------------------------------------------------------------------


def test_status_reports_the_conversation(client, conversation):
    response = _execute(client, "status", conversation["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["command"] == "/status"
    assert body["title"] == "会话状态"
    assert conversation["title"] in body["content"]
    assert "消息条数" in body["content"]
    assert body["data"]["conversation_id"] == conversation["id"]


def test_status_says_no_run_yet(client, conversation):
    body = _execute(client, "status", conversation["id"]).json()
    assert "还没有运行过" in body["content"]
    assert body["data"]["run"] is None


def test_status_reports_the_last_run(client, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )

    body = _execute(client, "status", conversation["id"]).json()
    assert "succeeded" in body["content"]
    assert body["data"]["run"]["status"] == "succeeded"
    assert body["data"]["run"]["model"]


def test_status_does_not_invent_token_numbers(client, conversation):
    """模型没上报 token 时要写「未上报」，不能写 0。

    Mock provider 不返回 usage，所以这里必然是「没上报」。
    写成 0 就是把「不知道」说成「没用」。
    """
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "你好"},
    )

    body = _execute(client, "status", conversation["id"]).json()
    assert "未上报" in body["content"]
    assert body["data"]["run"]["prompt_tokens"] is None
    assert body["data"]["run"]["completion_tokens"] is None


# ---------------------------------------------------------------------------
# 执行：/memory
# ---------------------------------------------------------------------------


def test_memory_is_empty_at_first(client, conversation):
    body = _execute(client, "memory", conversation["id"]).json()
    assert "没有长期记忆" in body["content"]
    assert body["data"]["memories"] == []


def test_memory_lists_agent_and_tenant_scoped_memories(client, agent, conversation):
    client.post("/api/v1/memories", json={"content": "项目用深色主题", "agent_id": agent["id"]})
    client.post("/api/v1/memories", json={"content": "租户级约定"})

    body = _execute(client, "memory", conversation["id"]).json()
    assert "项目用深色主题" in body["content"]
    # 租户级记忆运行时也会注入，少列它会让人以为模型没记住
    assert "租户级约定" in body["content"]
    scopes = {item["scope"] for item in body["data"]["memories"]}
    assert scopes == {"Agent", "租户"}


def test_memory_excludes_other_agents_memories(client, conversation):
    other = client.post("/api/v1/agents", json={"name": "别的 Agent"}).json()
    client.post("/api/v1/memories", json={"content": "别的 Agent 的记忆", "agent_id": other["id"]})

    body = _execute(client, "memory", conversation["id"]).json()
    assert "别的 Agent 的记忆" not in body["content"]


# ---------------------------------------------------------------------------
# 审计与租户
# ---------------------------------------------------------------------------


def test_execute_is_audited(client, conversation):
    _execute(client, "status", conversation["id"])

    logs = client.get("/api/v1/audit-logs", params={"action": "slash.execute"}).json()
    assert logs["total"] == 1
    assert logs["items"][0]["resource"] == "slash:status"
    # 前缀匹配会让 "slash.execute" 命中 "slash.executed"，
    # 所以要断言动作名本身。
    assert logs["items"][0]["action"] == "slash.execute"


def test_execute_is_tenant_scoped(client, tenant_key, conversation):
    """别的租户的会话：404，不是 403。"""
    other = tenant_key("tenant-b")
    response = client.post(
        "/api/v1/slash/execute",
        json={"command": "status", "conversation_id": conversation["id"]},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# /compact：手动压缩
# ---------------------------------------------------------------------------


def _seed_messages(conversation_id: str, count: int = 6) -> None:
    with SessionLocal() as db:
        for index in range(count):
            db.add(
                Message(
                    conversation_id=conversation_id,
                    role="user" if index % 2 == 0 else "assistant",
                    content=f"消息 {index} " + "内容" * 40,
                )
            )
        db.commit()


def test_compact_summarizes_history(client, conversation, monkeypatch):
    async def fake_summarize(*_args, **_kwargs):
        return "短摘要"

    monkeypatch.setattr("app.services.conversations.summarizer.summarize_history", fake_summarize)
    monkeypatch.setattr(settings, "context_summary_keep_messages", 2)
    _seed_messages(conversation["id"], 6)

    response = _execute(client, "compact", conversation["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "会话压缩"
    assert body["data"]["compressed"] is True
    assert body["data"]["covered_messages"] == 4
    assert body["data"]["remaining_messages"] == 2
    assert body["data"]["saved_chars"] > 0
    assert "已压缩 4 条" in body["content"]

    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        assert row.summary
        assert row.summary_message_count == 4


def test_compact_with_no_history_is_a_noop(client, conversation, monkeypatch):
    monkeypatch.setattr(settings, "context_summary_keep_messages", 2)
    body = _execute(client, "compact", conversation["id"]).json()
    assert body["data"]["compressed"] is False
    assert "没有新的历史" in body["content"]
    with SessionLocal() as db:
        assert db.get(Conversation, conversation["id"]).summary is None


def test_compact_requires_write_permission(client, conversation, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/slash/execute",
        json={"command": "compact", "conversation_id": conversation["id"]},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_compact_runs_through_the_gateway(client, conversation, monkeypatch):
    """不替换摘要器：真实走网关（配额/熔断/兜底），确认整条链路能跑通。"""
    monkeypatch.setattr(settings, "context_summary_keep_messages", 1)
    _seed_messages(conversation["id"], 3)
    response = _execute(client, "compact", conversation["id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data"]["compressed"] is True
    assert body["data"]["covered_messages"] == 2
    assert body["data"]["summary_chars"] > 0
    with SessionLocal() as db:
        assert db.get(Conversation, conversation["id"]).summary
