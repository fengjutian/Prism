"""知识图谱：构建进度、实体/关系落库、图谱检索。"""

from __future__ import annotations

import asyncio

from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import (
    KnowledgeBase,
    KnowledgeGraphDocument,
    KnowledgeGraphEntity,
    KnowledgeGraphJob,
    KnowledgeGraphRelation,
)
from app.services.knowledge_base import graph, graph_extract, graph_worker


def _create_base(client, name: str = "图谱库") -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _add_doc(client, base_id: str, content: str = "预算管理需要财务复核。") -> dict:
    response = client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents",
        json={"name": "预算手册", "content": content},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _fake_extract(db, *, model, filename, ordinal, text):
    return graph_extract.ChunkGraph(
        ordinal=ordinal,
        entities=(
            graph_extract.ChunkEntity(name="预算管理", type="concept", description="预算制度"),
            graph_extract.ChunkEntity(name="财务复核", type="organization", description="复核动作"),
        ),
        relations=(
            graph_extract.ChunkRelation(
                source="预算管理",
                target="财务复核",
                label="需要",
                description="预算管理需要财务复核",
                strength=8,
            ),
        ),
    )


def _build_and_process(client, *, content: str = "预算管理需要财务复核。") -> tuple[dict, dict]:
    base = _create_base(client)
    _add_doc(client, base["id"], content=content)
    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    result = asyncio.run(
        graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=_fake_extract)
    )
    assert result["status"] == "succeeded", result
    with SessionLocal() as db:
        job = db.get(KnowledgeGraphJob, job_id)
        assert job is not None
        return base, {
            "id": job.id,
            "status": job.status,
            "processed_documents": job.processed_documents,
            "total_documents": job.total_documents,
            "processed_chunks": job.processed_chunks,
            "total_chunks": job.total_chunks,
            "entity_count": job.entity_count,
            "relation_count": job.relation_count,
        }


def test_build_stores_entities_relations_and_progress(client):
    base, job = _build_and_process(client)
    assert job["status"] == "succeeded"
    assert job["processed_documents"] == job["total_documents"] == 1
    assert job["processed_chunks"] == job["total_chunks"] >= 1
    assert job["entity_count"] >= 2
    assert job["relation_count"] >= 1

    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count(KnowledgeGraphEntity.id)).where(
                    KnowledgeGraphEntity.knowledge_base_id == base["id"]
                )
            )
            or 0
        ) >= 2
        assert (
            db.scalar(
                select(func.count(KnowledgeGraphRelation.id)).where(
                    KnowledgeGraphRelation.knowledge_base_id == base["id"]
                )
            )
            or 0
        ) >= 1
        state = db.scalars(
            select(KnowledgeGraphDocument).where(
                KnowledgeGraphDocument.knowledge_base_id == base["id"]
            )
        ).one()
        assert state.status == graph.DOC_READY

        stats = graph.graph_stats(db, base["id"])
        assert stats["built"] is True
        assert stats["documents_ready"] == 1
        assert stats["entities"] == 2
        assert stats["relations"] == 1


def test_graph_search_returns_facts_and_evidence_chunks(client):
    base, _job = _build_and_process(client)
    with SessionLocal() as db:
        result = graph.graph_search(db, base["id"], "预算管理怎么审批", limit=8)
        assert result["facts"]
        assert "预算管理" in result["facts"][0]
        assert result["chunks"]
        assert result["chunks"][0]["document"] == "预算手册"
        assert result["entities"]
        assert result["relations"]
        view = graph.graph_view(db, base["id"])
        assert {node["name"] for node in view["nodes"]} >= {"预算管理", "财务复核"}
        assert view["edges"]


def test_graph_api_build_status_and_search(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_graph_enabled", True)
    base = _create_base(client)
    _add_doc(client, base["id"])

    build = client.post(f"/api/v1/knowledge-bases/{base['id']}/graph/build")
    assert build.status_code == 202, build.text
    job = build.json()
    assert job["status"] == "pending"
    assert job["total_documents"] == 1

    status = client.get(f"/api/v1/knowledge-bases/{base['id']}/graph/status")
    assert status.status_code == 200, status.text
    payload = status.json()
    assert payload["job"]["id"] == job["id"]
    assert payload["stats"]["built"] is False

    # 测试环境 worker 默认关闭，手动把任务跑完再验证状态与检索。
    with SessionLocal() as db:
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    asyncio.run(graph_worker.process_graph_job(job["id"], tenant_id=tenant_id, extractor=_fake_extract))

    status = client.get(f"/api/v1/knowledge-bases/{base['id']}/graph/status")
    assert status.status_code == 200
    assert status.json()["stats"]["built"] is True
    assert status.json()["job"]["status"] == "succeeded"

    search = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/graph/search",
        json={"query": "预算管理", "limit": 8},
    )
    assert search.status_code == 200, search.text
    assert search.json()["facts"]
    assert search.json()["chunks"]

    view = client.get(f"/api/v1/knowledge-bases/{base['id']}/graph")
    assert view.status_code == 200, view.text
    assert {node["name"] for node in view.json()["nodes"]} >= {"预算管理", "财务复核"}


def test_graph_parser_keeps_only_valid_entities_and_relations():
    parsed = graph_extract.parse_extraction(
        """
        ```json
        {"entities": [
          {"name": "预算管理", "type": "concept", "description": "制度"},
          {"name": "财务复核", "type": "organization", "description": "动作"},
          {"name": "x", "type": "concept", "description": "too short"}
        ], "relations": [
          {"source": "预算管理", "target": "财务复核", "relation": "需要", "strength": 8},
          {"source": "预算管理", "target": "不存在", "relation": "猜测", "strength": 9}
        ]}
        ```
        """,
        ordinal=3,
    )
    assert parsed.ordinal == 3
    assert {item.name for item in parsed.entities} == {"预算管理", "财务复核"}
    assert len(parsed.relations) == 1
    assert parsed.relations[0].label == "需要"
    assert parsed.relations[0].strength == 8
