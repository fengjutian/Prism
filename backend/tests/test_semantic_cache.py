"""语义缓存：开关、命中、失效、清理与租户隔离。"""

from __future__ import annotations

from app.core.config import settings
from app.models.entities import Agent
from app.db.session import SessionLocal
from app.services import semantic_cache


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "semantic_cache_enabled", True)
    monkeypatch.setattr(settings, "semantic_cache_threshold", 0.9)


def _agent(client, *, enabled: bool = True) -> dict:
    response = client.post(
        "/api/v1/agents",
        json={"name": "缓存 Agent", "semantic_cache_enabled": enabled},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _conversation(client, agent_id: str) -> dict:
    response = client.post(f"/api/v1/agents/{agent_id}/conversations", json={})
    assert response.status_code == 201, response.text
    return response.json()


def _send(client, conversation_id: str, content: str):
    return client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json={"content": content}
    )


def test_default_is_off(client):
    agent = _agent(client)
    from app.db.session import SessionLocal
    from app.models.entities import Agent
    with SessionLocal() as db:
        row = db.get(Agent, agent["id"])
        print("DB FLAG", repr(row.semantic_cache_enabled), "JSON", agent)
    assert agent["semantic_cache_enabled"] is False


def test_same_prompt_hits_cache_and_counts(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])

    first = _send(client, conversation["id"], "介绍一下你自己")
    assert first.status_code == 200, first.text
    stats = client.get(f"/api/v1/agents/{agent['id']}/semantic-cache").json()
    assert stats["entries"] == 1
    assert stats["hits"] == 0

    second = _send(client, conversation["id"], "介绍一下你自己！")
    assert second.status_code == 200, second.text
    # 标点/空白归一化后是同一条问题
    stats = client.get(f"/api/v1/agents/{agent['id']}/semantic-cache").json()
    assert stats["entries"] == 1
    assert stats["hits"] == 1
    assert second.json()["assistant_message"]["content"] == first.json()["assistant_message"]["content"]


def test_disabled_agent_does_not_cache(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client, enabled=False)
    conversation = _conversation(client, agent["id"])
    _send(client, conversation["id"], "你好")
    assert client.get(f"/api/v1/agents/{agent['id']}/semantic-cache").json()["entries"] == 0


def test_config_change_invalidates(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    _send(client, conversation["id"], "你好")
    assert client.get(f"/api/v1/agents/{agent['id']}/semantic-cache").json()["entries"] == 1

    # 改系统提示词 → config_hash 变化 → 旧条目不再命中
    client.patch(f"/api/v1/agents/{agent['id']}", json={"system_prompt": "你是一个新角色"})
    _send(client, conversation["id"], "你好")
    stats = client.get(f"/api/v1/agents/{agent['id']}/semantic-cache").json()
    assert stats["entries"] == 2
    assert stats["hits"] == 0


def test_clear_cache(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    conversation = _conversation(client, agent["id"])
    _send(client, conversation["id"], "你好")
    response = client.delete(f"/api/v1/agents/{agent['id']}/semantic-cache")
    assert response.status_code == 204
    assert client.get(f"/api/v1/agents/{agent['id']}/semantic-cache").json()["entries"] == 0


def test_lookup_requires_similarity_threshold(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    with SessionLocal() as db:
        record = db.get(Agent, agent["id"])
        semantic_cache.store(
            db, agent_id=record.id, model=record.model, config_hash="cfg",
            prompt="预算超支了怎么办", response="先冻结非必要开支。",
        )
        db.commit()
        hit = semantic_cache.lookup(
            db, agent_id=record.id, model=record.model, config_hash="cfg",
            prompt="今天天气怎么样",
        )
        assert hit is None


def test_wrong_config_hash_never_hits(client, monkeypatch):
    _enable(monkeypatch)
    agent = _agent(client)
    with SessionLocal() as db:
        record = db.get(Agent, agent["id"])
        semantic_cache.store(
            db, agent_id=record.id, model=record.model, config_hash="cfg-a",
            prompt="你好", response="你好呀。",
        )
        db.commit()
        assert semantic_cache.lookup(
            db, agent_id=record.id, model=record.model, config_hash="cfg-b", prompt="你好"
        ) is None
