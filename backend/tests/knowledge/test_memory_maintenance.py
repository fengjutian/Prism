"""M4：记忆库维护（体检 / VACUUM）。"""

from pathlib import Path

from app.services.memory_store.library import open_memory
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

pg_only = pytest.mark.skipif(not settings.database_url.startswith("postgresql"), reason="需要 PostgreSQL 记忆后端")


@pg_only
def test_pg_report_reads_shared_schema_counts():
    # PG 记忆库的表是**后端打开时**才建出来的（CREATE SCHEMA IF NOT EXISTS
    # prism_memory + CREATE TABLE IF NOT EXISTS ...），不是 alembic 迁移建的。
    # 全新 PG 实例上不先打开一次记忆库就没有这些表，体检脚本只会报
    # 「找不到 memory_nodes」——这条用例以前在真实 PG 上根本没跑过。
    with open_memory("default", None):
        pass

    info = memory_maintenance.pg_report("default")
    assert info["backend"] == "postgres"
    assert set(info["counts"]) == set(memory_maintenance._TABLES)
