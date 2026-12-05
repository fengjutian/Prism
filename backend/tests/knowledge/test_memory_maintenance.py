"""M4：记忆库维护（体检 / VACUUM）。"""

from pathlib import Path

from scripts import memory_maintenance


def _storage_path(client) -> Path:
    client.post("/api/v1/memories", json={"content": "让库文件先存在"})
    body = client.get("/api/v1/memories/storage").json()
    return Path(body["path"])


def test_report_counts_layers(client, agent):
    client.post("/api/v1/memories", json={"content": "体检目标", "agent_id": agent["id"]})
    path = _storage_path(client)

    info = memory_maintenance.report(path, "default", agent["id"])
    counts = dict(info["counts"])
    assert counts["atoms"] >= 1
    assert counts["raw_events"] >= 1
    assert int(info["bytes"]) > 0  # type: ignore[arg-type]


def test_vacuum_keeps_data_and_writes_backup(client, agent):
    path = _storage_path(client)
    before = memory_maintenance.report(path, "default", agent["id"])

    result = memory_maintenance.vacuum(path)
    assert int(result["after_bytes"]) <= int(result["before_bytes"])
    assert Path(str(result["backup"])).exists()

    after = memory_maintenance.report(path, "default", agent["id"])
    assert after["counts"] == before["counts"]
