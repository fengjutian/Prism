"""会话创建、分页与「最近活动」排序。"""

import json
import time

import httpx

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Conversation, Run, ToolArtifact, now_utc
from app.services.artifacts.service import artifact_storage_key
from app.services.conversations.conversation_knowledge import build_knowledge_block
from app.services.knowledge_base import rerank
from app.services.model_providers.model_gateway import ModelReply
from app.services.storage.registry import get_storage_backend
from tests.knowledge.test_memory import CapturingProvider, _use

# 时间戳精度在 Windows 上约 15ms，留出余量再比较先后。
_STEP = 0.05


def test_create_conversation(client, agent):
    response = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={"title": "第一个会话"},
    )
    assert response.status_code == 201

    body = response.json()
    assert body["agent_id"] == agent["id"]
    assert body["title"] == "第一个会话"


def test_create_conversation_for_missing_agent_returns_404(client):
    response = client.post("/api/v1/agents/nope/conversations", json={"title": "t"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_list_conversations_is_scoped_to_agent(client):
    first = client.post("/api/v1/agents", json={"name": "a1"}).json()
    second = client.post("/api/v1/agents", json={"name": "a2"}).json()
    client.post(f"/api/v1/agents/{first['id']}/conversations", json={"title": "only-a1"})

    page = client.get(f"/api/v1/agents/{first['id']}/conversations").json()
    assert page["total"] == 1
    assert client.get(f"/api/v1/agents/{second['id']}/conversations").json()["total"] == 0


def test_conversation_list_order_follows_latest_activity(client, agent):
    """回归：发消息曾不推进 updated_at，导致活跃会话不会排到最前。"""
    older = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={"title": "older"}).json()
    time.sleep(_STEP)
    newer = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={"title": "newer"}).json()

    ids = [c["id"] for c in client.get(f"/api/v1/agents/{agent['id']}/conversations").json()["items"]]
    assert ids == [newer["id"], older["id"]]

    # 给旧会话发一条消息，它应该回到列表最前
    time.sleep(_STEP)
    assert client.post(f"/api/v1/conversations/{older['id']}/messages", json={"content": "hi"}).status_code == 200

    ids = [c["id"] for c in client.get(f"/api/v1/agents/{agent['id']}/conversations").json()["items"]]
    assert ids == [older["id"], newer["id"]]


def test_sending_message_advances_conversation_updated_at(client, conversation):
    """回归：updated_at 曾完全不随新消息变化。"""
    before = conversation["updated_at"]
    time.sleep(_STEP)

    client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "hi"})

    after = client.get(f"/api/v1/agents/{conversation['agent_id']}/conversations").json()["items"][0]
    assert after["updated_at"] > before
    assert after["updated_at"] <= now_utc().isoformat()


def test_get_single_conversation(client, conversation):
    """搜索结果要能直接跳进会话——得能只取一个会话。"""
    response = client.get(f"/api/v1/conversations/{conversation['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == conversation["id"]
    assert body["agent_id"] == conversation["agent_id"]


def test_get_conversation_for_missing_id_returns_404(client):
    response = client.get("/api/v1/conversations/nope")
    assert response.status_code == 404


def test_delete_conversation_removes_it(client, conversation):
    assert (
        client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "hi"}).status_code
        == 200
    )
    response = client.delete(f"/api/v1/conversations/{conversation['id']}")
    assert response.status_code == 204
    assert client.get(f"/api/v1/conversations/{conversation['id']}").status_code == 404


def test_delete_conversation_removes_its_artifacts(client, conversation):
    with SessionLocal() as db:
        run = Run(id="run-delete-artifacts", conversation_id=conversation["id"], status="succeeded")
        artifact = ToolArtifact(
            invocation_id="inv-delete-artifacts",
            run_id=run.id,
            conversation_id=conversation["id"],
            tool_name="demo",
            path="report.txt",
            size_bytes=6,
            sha256="0" * 64,
        )
        legacy = ToolArtifact(
            invocation_id="inv-delete-legacy",
            run_id=run.id,
            conversation_id=None,
            tool_name="demo",
            path="legacy.txt",
            size_bytes=6,
            sha256="0" * 64,
        )
        db.add_all([run, artifact, legacy])
        db.commit()
        artifact_id = artifact.id
        legacy_id = legacy.id
        key = artifact_storage_key(artifact)
        legacy_key = artifact_storage_key(legacy)
        assert key is not None
        assert legacy_key is not None
        get_storage_backend().write_bytes(key, b"report")
        get_storage_backend().write_bytes(legacy_key, b"legacy")

    assert client.delete(f"/api/v1/conversations/{conversation['id']}").status_code == 204

    with SessionLocal() as db:
        assert db.get(ToolArtifact, artifact_id) is None
        assert db.get(ToolArtifact, legacy_id) is None
    assert not get_storage_backend().exists(key)
    assert not get_storage_backend().exists(legacy_key)


def test_delete_missing_conversation_returns_404(client):
    assert client.delete("/api/v1/conversations/nope").status_code == 404


def test_get_conversation_is_tenant_isolated(client, conversation, tenant_key):
    key_b = tenant_key("tenant-b")
    response = client.get(
        f"/api/v1/conversations/{conversation['id']}", headers={"Authorization": f"Bearer {key_b}"}
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 会话级模型覆盖与知识库绑定
# ---------------------------------------------------------------------------


def test_update_conversation_model_override(client, conversation):
    response = client.patch(f"/api/v1/conversations/{conversation['id']}", json={"model": "mock-override"})
    assert response.status_code == 200
    assert response.json()["model"] == "mock-override"

    # 空串 = 取消覆盖，回到跟随 Agent
    cleared = client.patch(f"/api/v1/conversations/{conversation['id']}", json={"model": ""})
    assert cleared.json()["model"] is None


def test_conversation_model_override_drives_the_run(client, conversation):
    """切模型要真的切到那一轮调用上，而不只是存了一个字段。"""
    client.patch(f"/api/v1/conversations/{conversation['id']}", json={"model": "mock-override"})

    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "你好"})
    assert response.status_code == 200, response.text
    # MockProvider 会把收到的模型名写进回复，用它验证网关拿到的确实是覆盖值
    assert "mock-override" in response.json()["assistant_message"]["content"]


def test_binding_unknown_knowledge_base_is_rejected(client, conversation):
    response = client.patch(
        f"/api/v1/conversations/{conversation['id']}",
        json={"knowledge_base_ids": ["missing-base"]},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_bound_knowledge_base_is_retrieved_for_the_turn(client, conversation):
    base = client.post("/api/v1/knowledge-bases", json={"name": "会议纪要"}).json()
    client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "北极会议", "content": "北极项目决定冻结非必要支出，负责人下周确认。"},
    )
    patched = client.patch(
        f"/api/v1/conversations/{conversation['id']}",
        json={"knowledge_base_ids": [base["id"], base["id"]]},
    )
    # 重复 id 去重，不会出现「同一个库检索两次」
    assert patched.json()["knowledge_base_ids"] == [base["id"]]

    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        assert row is not None
        block = build_knowledge_block(
            db,
            knowledge_base_ids=list(row.knowledge_base_ids),
            agent_id=row.agent_id,
            query="北极项目决定了什么？",
        )
    assert "冻结非必要支出" in block.text
    assert "[K1]" in block.text
    assert block.bases_used == 1


def test_bound_knowledge_base_without_hits_injects_nothing(client, conversation):
    base = client.post("/api/v1/knowledge-bases", json={"name": "空库"}).json()
    client.patch(
        f"/api/v1/conversations/{conversation['id']}",
        json={"knowledge_base_ids": [base["id"]]},
    )
    with SessionLocal() as db:
        row = db.get(Conversation, conversation["id"])
        assert row is not None
        block = build_knowledge_block(
            db,
            knowledge_base_ids=list(row.knowledge_base_ids),
            agent_id=row.agent_id,
            query="完全无关的问题",
        )
    assert block.text == ""


def test_default_and_explicit_bases_share_ranking_and_respect_agent_gate(client, agent, monkeypatch):
    def create_base(name, **extra):
        response = client.post("/api/v1/knowledge-bases", json={"name": name, **extra})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    explicit = create_base("Explicit")
    default = create_base("Default")
    blocked = create_base("Restricted", allowed_agent_ids=["different-agent"])
    for base, names in [
        (explicit, ["Shared", "Alpha"]),
        (default, ["Shared", "Beta", "Gamma", "Delta"]),
        (blocked, ["Restricted"]),
    ]:
        for name in names:
            response = client.post(
                f"/api/v1/knowledge-bases/{base}/documents",
                json={"name": name, "content": f"Budget {name}"},
            )
            assert response.status_code == 201, response.text
    response = client.patch(
        f"/api/v1/agents/{agent['id']}",
        json={"default_knowledge_base_ids": [explicit, default, blocked]},
    )
    assert response.status_code == 200, response.text
    defaults = response.json()["default_knowledge_base_ids"]
    assert defaults == [explicit, default, blocked]
    invalid = client.patch(f"/api/v1/agents/{agent['id']}", json={"default_knowledge_base_ids": ["missing"]})
    assert invalid.status_code == 422

    monkeypatch.setattr(settings, "knowledge_rerank_enabled", True)
    monkeypatch.setattr(settings, "knowledge_rerank_base_url", "https://rank.example/v1")
    monkeypatch.setattr(settings, "knowledge_rerank_api_key", "test-key")
    monkeypatch.setattr(settings, "knowledge_rerank_model", "test-model")
    sent = []
    fail = False

    def respond(request):
        assert request.url.path == "/v1/rerank"
        body = json.loads(request.content)
        sent.append(body["documents"])
        if fail:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": index, "relevance_score": 1.0 if text == "Budget Delta" else 0.0}
                    for index, text in enumerate(body["documents"])
                ]
            },
        )

    client_class = httpx.Client
    monkeypatch.setattr(
        rerank.httpx,
        "Client",
        lambda **kwargs: client_class(transport=httpx.MockTransport(respond), **kwargs),
    )
    with SessionLocal() as db:
        block = build_knowledge_block(
            db,
            knowledge_base_ids=[explicit],
            default_knowledge_base_ids=defaults,
            agent_id=agent["id"],
            query="Budget",
        )
    assert len(sent) == 1
    assert sorted(sent[0]) == ["Budget Alpha", "Budget Beta", "Budget Delta", "Budget Gamma", "Budget Shared"]
    assert block.citations[0]["document"] == "Delta"
    assert block.citations[0]["base_id"] == default
    assert block.directory.count(explicit) == 1
    assert blocked not in block.directory and "Restricted" not in block.text

    provider = CapturingProvider()
    _use(monkeypatch, provider)
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()
    turn = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "Budget"})
    assert turn.status_code == 200, turn.text
    assert default not in provider.system_prompt and "[K1]" not in provider.system_prompt
    background = provider.calls[-1][1]
    assert background["role"] == "user"
    assert default in background["content"] and "[K1]" in background["content"]
    assert blocked not in str(provider.calls[-1])

    fail = True
    result = client.post(
        f"/api/v1/knowledge-bases/{explicit}/search",
        json={"query": "Budget", "include_diagnostics": True},
    )
    assert result.status_code == 200
    assert result.json()["diagnostics"]["rerank_status"] == "fallback"
    assert result.json()["count"] == 2

    # 聊天路径也要能看见「重排降级」：注入照常，但块上带标记、运行事件里有记录
    with SessionLocal() as db:
        degraded = build_knowledge_block(
            db,
            knowledge_base_ids=[explicit],
            default_knowledge_base_ids=defaults,
            agent_id=agent["id"],
            query="Budget",
        )
    assert degraded.rerank_fallback is True

    turn = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "Budget"})
    assert turn.status_code == 200, turn.text
    events = client.get(f"/api/v1/runs/{turn.json()['run_id']}/events").json()["items"]
    assert any(item["type"] == "knowledge.rerank.fallback" for item in events)


def test_bound_knowledge_citation_survives_reload_and_opens_original_chunk(client, agent, monkeypatch):
    _use(monkeypatch, CapturingProvider([ModelReply(text="北极项目冻结支出 [K1]。")]))
    base = client.post("/api/v1/knowledge-bases", json={"name": "会议纪要"}).json()
    path = f"/api/v1/knowledge-bases/{base['id']}"
    document = client.post(
        path + "/documents",
        json={
            "name": "会议",
            "content": "北极项目决定冻结非必要支出。",
        },
    ).json()
    conversation = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={
            "knowledge_base_ids": [base["id"]],
        },
    ).json()
    messages = f"/api/v1/conversations/{conversation['id']}/messages"
    response = client.post(messages, json={"content": "北极项目冻结什么？"})
    assert response.status_code == 200, response.text
    (citation,) = response.json()["assistant_message"]["citations"]
    assert citation["label"] == "K1"
    assert citation["document_id"] == document["id"]
    persisted = client.get(messages).json()["items"][-1]["citations"]
    assert persisted == [citation]
    source = f"{path}/documents/{document['id']}/passages/{citation['seq']}"
    assert client.get(source, params={"chunk_id": citation["chunk_id"]}).status_code == 200
    assert client.get(source, params={"chunk_id": "stale-chunk"}).status_code == 404


def test_fork_keeps_conversation_model_and_knowledge_bases(client, agent):
    base = client.post("/api/v1/knowledge-bases", json={"name": "分叉库"}).json()
    created = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={"title": "带设置", "model": "mock-override", "knowledge_base_ids": [base["id"]]},
    ).json()
    assert created["model"] == "mock-override"

    forked = client.post(f"/api/v1/conversations/{created['id']}/fork", json={}).json()
    assert forked["conversation"]["model"] == "mock-override"
    assert forked["conversation"]["knowledge_base_ids"] == [base["id"]]
