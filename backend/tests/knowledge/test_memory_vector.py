"""记忆库向量索引接线与去重压缩。"""

from __future__ import annotations

from pathlib import Path

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.memory_store.library import LibraryStore, open_memory
from app.services.memory_store.vector_index import LocalVectorIndex


def test_local_vector_index_roundtrip_and_namespace_isolation(tmp_path: Path):
    index = LocalVectorIndex(path=tmp_path / "vectors.sqlite", namespace="tenant-a")
    index.ensure_collection(3)
    index.upsert("a", [1.0, 0.0, 0.0], {})
    index.upsert("b", [0.0, 1.0, 0.0], {"entity_id": "e1"})

    assert index.search([1.0, 0.0, 0.0], limit=1) == ["a"]
    assert index.search([0.0, 1.0, 0.0], limit=5, where={"entity_id": "e1"}) == ["b"]
    assert index.search([0.0, 1.0, 0.0], limit=5, where={"entity_id": "other"}) == []

    other = LocalVectorIndex(path=tmp_path / "vectors.sqlite", namespace="tenant-b")
    other.ensure_collection(3)
    assert other.search([1.0, 0.0, 0.0]) == []

    index.delete("a")
    assert index.search([1.0, 0.0, 0.0]) == ["b"]


def test_open_memory_wires_vector_index_only_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "memory_vector_enabled", False)
    with open_memory("default", "agent-vector-off") as memory:
        assert memory.vector_index is None

    monkeypatch.setattr(settings, "memory_vector_enabled", True)
    with open_memory("default", "agent-vector-on") as memory:
        assert memory.vector_index is not None
        node = memory.store("预算管理的第一条原则是先冻结非必要支出", topic="预算原则")
        atom_id = node.atom_id or node.id
        vector = memory.embedding_provider.embed("冻结非必要支出")
        assert atom_id in memory.vector_index.search(vector, limit=10)


def test_existing_atoms_can_be_backfilled_after_enabling(monkeypatch):
    monkeypatch.setattr(settings, "memory_vector_enabled", False)
    with open_memory("default", "agent-backfill") as memory:
        node = memory.store("预算管理的第一条原则是先冻结非必要支出", topic="预算原则")
        atom_id = node.atom_id or node.id

    monkeypatch.setattr(settings, "memory_vector_enabled", True)
    with SessionLocal() as db:
        assert LibraryStore(db, "default").backfill_vectors(agent_id="agent-backfill") >= 1

    with open_memory("default", "agent-backfill") as memory:
        vector = memory.embedding_provider.embed("冻结非必要支出")
        assert atom_id in memory.vector_index.search(vector, limit=10)


def test_memory_consolidation_merges_near_duplicates(client, agent):
    with SessionLocal() as db:
        store = LibraryStore(db, "default")
        first = store.save(
            "预算管理的第一条原则是先冻结非必要支出，再安排必要采购。",
            agent_id=agent["id"],
            tags=["预算"],
        )
        second = store.save(
            "预算管理的第一条原则是先冻结非必要支出，再安排必要采买。",
            agent_id=agent["id"],
            tags=["预算"],
        )
        assert first.id != second.id

        preview = store.consolidate(agent_id=agent["id"], dry_run=True)
        assert preview["dry_run"] is True
        assert preview["duplicate_clusters_found"] >= 1
        assert preview["atoms_deprecated"] >= 1

        applied = store.consolidate(agent_id=agent["id"], dry_run=False)
        assert applied["atoms_deprecated"] >= 1

    response = client.post(
        "/api/v1/memories/consolidate",
        json={"agent_id": agent["id"], "dry_run": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["dry_run"] is False
