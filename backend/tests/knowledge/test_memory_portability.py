from uuid import uuid4

from app.core.config import settings


def _memory(client, content, agent_id=None, tags=None):
    response = client.post("/api/v1/memories", json={"content": content, "agent_id": agent_id, "tags": tags or []})
    assert response.status_code == 201


def test_memory_archive_round_trip_is_scoped_and_skips_duplicates(client, agent):
    target = client.post("/api/v1/agents", json={"name": "Target"}).json()
    _memory(client, "private", agent["id"], ["tag"])
    _memory(client, "shared")
    _memory(client, "unrelated", target["id"])

    response = client.get(f"/api/v1/agents/{agent['id']}/memories/export")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    archive = response.json()
    assert archive["format"] == "prism.agent-memories"
    assert archive["memories"] == [{"content": "private", "tags": ["tag"], "sensitivity": "L1"}]

    path = f"/api/v1/agents/{target['id']}/memories/import"
    assert client.post(path, json=archive).json() == {"created": 1, "skipped": 0}
    assert client.post(path, json=archive).json() == {"created": 0, "skipped": 1}
    items = client.get("/api/v1/memories", params={"q": "private"}).json()["items"]
    assert {item["agent_id"] for item in items} == {agent["id"], target["id"]}
    assert all(item["source_conversation_id"] is None for item in items)


def test_memory_archive_accepts_legacy_product_format(client, agent):
    archive = {
        "format": "open-agent-os.agent-memories",
        "version": 1,
        "memories": [{"content": f"legacy-{uuid4().hex}"}],
    }

    response = client.post(f"/api/v1/agents/{agent['id']}/memories/import", json=archive)

    assert response.status_code == 200
    assert response.json() == {"created": 1, "skipped": 0}


def test_memory_archive_routes_enforce_permissions_and_tenant(client, agent, make_key, tenant_key):
    base = f"/api/v1/agents/{agent['id']}/memories"
    for key, status in [(make_key("viewer"), 403), (tenant_key("memory-other"), 404)]:
        headers = {"Authorization": f"Bearer {key}"}
        assert client.get(f"{base}/export", headers=headers).status_code == status
        assert client.post(f"{base}/import", json={}, headers=headers).status_code == status


def test_memory_archive_rejects_invalid_and_large_payloads(client, agent, monkeypatch):
    """整个归档被拒时一条都不该落库。

    用唯一内容 + `q` 过滤来断言「没写进去」，而不是全局 `total == 0`：
    `client` 是 session 级夹具，整个进程共用一个库，别的用例（包括本文件的
    上一个用例）早就写过记忆——按全局 total 断言会随执行顺序红绿。
    """
    marker = f"reject-{uuid4().hex}"
    path = f"/api/v1/agents/{agent['id']}/memories/import"
    archive = {
        "format": "prism.agent-memories",
        "version": 1,
        "memories": [{"content": marker}, {"content": " "}],
    }
    assert client.post(path, json=archive).status_code == 422
    assert client.get("/api/v1/memories", params={"q": marker}).json()["total"] == 0
    monkeypatch.setattr(settings, "backup_max_bytes", 16)
    assert client.post(path, json=archive).status_code == 413
