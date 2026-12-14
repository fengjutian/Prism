"""M4：记忆统计与存储占用。

每个用例都用**全新租户**：`client` 是 session 级夹具，整个进程共用一个库，
按「全局 stats 从 0 开始」断言会随执行顺序红绿——本文件曾因此在全量跑里连续
失败（前一个文件写过记忆，这里就再也看不到 0）。
"""

from __future__ import annotations

from uuid import uuid4


def _key(tenant_key) -> str:
    return tenant_key(f"stats-{uuid4().hex[:8]}")


def _headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_stats_start_empty(client, tenant_key):
    body = client.get("/api/v1/memories/stats", headers=_headers(_key(tenant_key))).json()
    assert body == {"atoms": 0, "candidates": 0, "raw_events": 0, "episodes": 0}


def test_stats_reflect_writes(client, tenant_key):
    key = _key(tenant_key)
    client.post("/api/v1/memories", json={"content": "统计测试记忆"}, headers=_headers(key))
    body = client.get("/api/v1/memories/stats", headers=_headers(key)).json()
    assert body["atoms"] == 1


def test_stats_can_scope_to_one_agent(client, tenant_key):
    key = _key(tenant_key)
    headers = _headers(key)
    agent = client.post("/api/v1/agents", json={"name": "统计 Agent"}, headers=headers).json()
    other = client.post("/api/v1/agents", json={"name": "另一个", "model": "gpt-4o-mini"}, headers=headers).json()
    client.post("/api/v1/memories", json={"content": "租户级", "agent_id": None}, headers=headers)
    client.post("/api/v1/memories", json={"content": "属于另一个", "agent_id": other["id"]}, headers=headers)

    scoped = client.get("/api/v1/memories/stats", params={"agent_id": agent["id"]}, headers=headers).json()
    assert scoped["atoms"] == 1  # 只算租户级 + 该 Agent


def test_storage_reports_sqlite(client, tenant_key):
    key = _key(tenant_key)
    client.post("/api/v1/memories", json={"content": "让库文件先存在"}, headers=_headers(key))
    body = client.get("/api/v1/memories/storage", headers=_headers(key)).json()
    assert body["backend"] == "sqlite"
    assert body["path"].endswith(".sqlite")
    assert body["bytes"] > 0


def test_episodes_and_journal_endpoints(client, tenant_key):
    key = _key(tenant_key)
    headers = _headers(key)
    agent = client.post("/api/v1/agents", json={"name": "日志 Agent"}, headers=headers).json()

    episodes = client.get("/api/v1/memories/episodes", params={"agent_id": agent["id"]}, headers=headers).json()
    assert episodes["items"] == []

    created = client.post(
        "/api/v1/memories", json={"content": "日志测试", "agent_id": agent["id"]}, headers=headers
    ).json()
    client.delete(f"/api/v1/memories/{created['id']}", headers=headers)
    journal = client.get("/api/v1/memories/journal", params={"agent_id": agent["id"]}, headers=headers).json()
    assert journal["items"], "删除后应留下 journal 记录"
    assert any(item["atom_id"] == created["id"] for item in journal["items"])
