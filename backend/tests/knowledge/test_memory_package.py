"""M4：`.hmpkg` 整包导出/导入（L0-L4 完整迁移）。"""


def test_package_roundtrip(client, agent):
    client.post(
        "/api/v1/memories",
        json={"content": "项目统一使用深色主题", "agent_id": agent["id"]},
    )

    export = client.get(f"/api/v1/agents/{agent['id']}/memories/package")
    assert export.status_code == 200, export.text
    assert export.content[:2] == b"PK"

    other = client.post("/api/v1/agents", json={"name": "目标 Agent", "model": "gpt-4o-mini"}).json()
    imported = client.post(
        f"/api/v1/agents/{other['id']}/memories/package",
        content=export.content,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["applied"] > 0

    stats = client.get("/api/v1/memories/stats", params={"agent_id": other["id"]}).json()
    assert stats["atoms"] >= 1


def test_package_rejects_non_zip(client, agent):
    response = client.post(
        f"/api/v1/agents/{agent['id']}/memories/package",
        content=b"not a package",
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 422


def test_package_export_is_audited(client, agent):
    client.post("/api/v1/memories", json={"content": "打包审计", "agent_id": agent["id"]})
    client.get(f"/api/v1/agents/{agent['id']}/memories/package")
    logs = client.get("/api/v1/audit-logs", params={"action": "memory.package.export"}).json()
    assert logs["total"] == 1
