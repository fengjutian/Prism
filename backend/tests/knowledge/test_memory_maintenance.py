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


# ---------------------------------------------------------------------------
# PostgreSQL：本地没有 PG 时跳过；DATABASE_URL 指向 PG 的 CI 才会真正跑
# ---------------------------------------------------------------------------


import pytest  # noqa: E402

from app.core.config import settings  # noqa: E402

pg_only = pytest.mark.skipif(
    not settings.database_url.startswith("postgresql"), reason="需要 PostgreSQL 记忆后端"
)


@pg_only
def test_pg_report_reads_shared_schema_counts():
    info = memory_maintenance.pg_report("default")
    assert info["backend"] == "postgres"
    assert set(info["counts"]) == set(memory_maintenance._TABLES)
