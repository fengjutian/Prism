"""M4：记忆统计与存储占用。"""


def test_stats_start_empty(client):
    body = client.get("/api/v1/memories/stats").json()
    assert body == {"atoms": 0, "candidates": 0, "raw_events": 0, "episodes": 0}


def test_stats_reflect_writes(client):
    client.post("/api/v1/memories", json={"content": "统计测试记忆"})
    body = client.get("/api/v1/memories/stats").json()
    assert body["atoms"] == 1


def test_stats_can_scope_to_one_agent(client, agent):
    other = client.post("/api/v1/agents", json={"name": "另一个", "model": "gpt-4o-mini"}).json()
    client.post("/api/v1/memories", json={"content": "租户级", "agent_id": None})
    client.post("/api/v1/memories", json={"content": "属于另一个", "agent_id": other["id"]})

    scoped = client.get("/api/v1/memories/stats", params={"agent_id": agent["id"]}).json()
    assert scoped["atoms"] == 1  # 只算租户级 + 该 Agent


def test_storage_reports_sqlite(client):
    client.post("/api/v1/memories", json={"content": "让库文件先存在"})
    body = client.get("/api/v1/memories/storage").json()
    assert body["backend"] == "sqlite"
    assert body["path"].endswith(".sqlite")
    assert body["bytes"] > 0


def test_episodes_and_journal_endpoints(client, agent):
    episodes = client.get("/api/v1/memories/episodes", params={"agent_id": agent["id"]}).json()
    assert episodes["items"] == []

    created = client.post(
        "/api/v1/memories", json={"content": "日志测试", "agent_id": agent["id"]}
    ).json()
    client.delete(f"/api/v1/memories/{created['id']}")
    journal = client.get("/api/v1/memories/journal", params={"agent_id": agent["id"]}).json()
    assert journal["items"], "删除后应留下 journal 记录"
    assert any(item["atom_id"] == created["id"] for item in journal["items"])
