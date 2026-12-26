"""知识图谱：构建进度、实体/关系落库、图谱检索。"""

from __future__ import annotations

import asyncio
from uuid import uuid4

from sqlalchemy import func, select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_var
from app.core.security import Principal
from app.db.session import SessionLocal
from app.models.entities import (
    KnowledgeBase,
    KnowledgeGraphDocument,
    KnowledgeGraphEntity,
    KnowledgeGraphJob,
    KnowledgeGraphRelation,
)
from app.services.conversations.conversation_knowledge import build_knowledge_block
from app.services.identity.tenants import create_membership
from app.services.knowledge_base import (
    graph,
    graph_aliases,
    graph_coref,
    graph_extract,
    graph_reports,
    graph_worker,
)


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
        base_row = db.get(KnowledgeBase, base["id"])
        assert base_row is not None
        tenant_id = base_row.tenant_id
    result = asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=_fake_extract))
    assert result["status"] == "succeeded", result
    with SessionLocal() as db:
        job_row = db.get(KnowledgeGraphJob, job_id)
        assert job_row is not None
        return base, {
            "id": job_row.id,
            "status": job_row.status,
            "processed_documents": job_row.processed_documents,
            "total_documents": job_row.total_documents,
            "processed_chunks": job_row.processed_chunks,
            "total_chunks": job_row.total_chunks,
            "entity_count": job_row.entity_count,
            "relation_count": job_row.relation_count,
        }


def _principal_with_limit(db, level: str) -> Principal:
    subject = f"graph-{level.lower()}-{uuid4().hex}"
    create_membership(db, subject=subject, role="developer", max_sensitivity=level)
    db.commit()
    return Principal(key_id=subject, name=f"graph-{level}", role="developer", tenant_id="default")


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
            select(KnowledgeGraphDocument).where(KnowledgeGraphDocument.knowledge_base_id == base["id"])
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


def test_graph_build_fails_when_every_document_fails(client):
    base = _create_base(client)
    _add_doc(client, base["id"])

    async def failing_extract(db, *, model, filename, ordinal, text):
        raise ValueError("知识图谱抽取返回了无效 JSON")

    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        base_row = db.get(KnowledgeBase, base["id"])
        assert base_row is not None
        tenant_id = base_row.tenant_id

    result = asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=failing_extract))
    assert result["status"] == "failed"
    assert "1 of 1 documents failed" in result["error"]
    assert "无效 JSON" in result["error"]

    with SessionLocal() as db:
        job_row = db.get(KnowledgeGraphJob, job_id)
        assert job_row is not None
        assert job_row.status == graph.JOB_FAILED
        state = db.scalars(
            select(KnowledgeGraphDocument).where(KnowledgeGraphDocument.knowledge_base_id == base["id"])
        ).one()
        assert state.status == graph.DOC_FAILED
        stats = graph.graph_stats(db, base["id"])
        assert stats["built"] is False
        assert stats["documents_failed"] == 1


def test_graph_build_stops_when_model_is_not_configured(client):
    base = _create_base(client)
    _add_doc(client, base["id"], content="预算管理需要财务复核。" * 200)
    calls = 0

    async def unconfigured_extract(db, *, model, filename, ordinal, text):
        nonlocal calls
        calls += 1
        raise AppError(
            ErrorCode.MODEL_NOT_CONFIGURED,
            "模型未配置：请设置 MODEL_API_KEY，或配置本地 Ollama 模型",
            status_code=424,
        )

    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        base_row = db.get(KnowledgeBase, base["id"])
        assert base_row is not None
        tenant_id = base_row.tenant_id
        total_chunks = job.total_chunks
    assert total_chunks > 1

    result = asyncio.run(
        graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=unconfigured_extract)
    )
    assert result["status"] == "failed"
    assert "模型未配置" in result["error"]
    assert calls == 1

    with SessionLocal() as db:
        job_row = db.get(KnowledgeGraphJob, job_id)
        assert job_row is not None
        assert job_row.status == graph.JOB_FAILED
        assert job_row.processed_documents == 0
        stats = graph.graph_stats(db, base["id"])
        assert stats["built"] is False
        assert stats["documents_failed"] == 1


def test_graph_build_uses_configured_default_model(client, monkeypatch):
    base = _create_base(client)
    _add_doc(client, base["id"])
    alias = "local:minimax:MiniMax-M3.1-Flash"
    models: list[str] = []

    async def capturing_extract(db, *, model, filename, ordinal, text):
        models.append(model)
        return await _fake_extract(db, model=model, filename=filename, ordinal=ordinal, text=text)

    monkeypatch.setattr(settings, "knowledge_graph_model", "")
    monkeypatch.setattr(graph_worker, "effective_default_model", lambda: alias)
    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        base_row = db.get(KnowledgeBase, base["id"])
        assert base_row is not None
        tenant_id = base_row.tenant_id

    result = asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=capturing_extract))
    assert result["status"] == "succeeded"
    assert models == [alias]


def test_graph_summary_and_coreference_use_configured_default_model(monkeypatch):
    alias = "local:minimax:MiniMax-M3.1-Flash"
    monkeypatch.setattr(settings, "knowledge_graph_model", "")
    monkeypatch.setattr(graph_reports, "effective_default_model", lambda: alias)
    monkeypatch.setattr(graph_coref, "effective_default_model", lambda: alias)
    assert graph_reports._model_name() == alias
    assert graph_coref._model_name() == alias
    assert graph_coref._model_name("explicit-model") == "explicit-model"

    monkeypatch.setattr(settings, "knowledge_graph_model", "graph-only-model")
    assert graph_reports._model_name() == "graph-only-model"
    assert graph_worker._model_name() == "graph-only-model"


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


def test_graph_rebuild_reuses_cached_chunk_extraction(client):
    base = _create_base(client)
    _add_doc(client, base["id"])
    calls: list[str] = []

    async def counting(db, *, model, filename, ordinal, text):
        calls.append(text)
        return await _fake_extract(db, model=model, filename=filename, ordinal=ordinal, text=text)

    with SessionLocal() as db:
        first = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        first_id = first.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    asyncio.run(graph_worker.process_graph_job(first_id, tenant_id=tenant_id, extractor=counting))
    first_calls = len(calls)
    assert first_calls >= 1

    with SessionLocal() as db:
        second = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        second_id = second.id
    asyncio.run(graph_worker.process_graph_job(second_id, tenant_id=tenant_id, extractor=counting))
    assert len(calls) == first_calls

    with SessionLocal() as db:
        job = db.get(KnowledgeGraphJob, second_id)
        assert job is not None
        assert job.status == graph.JOB_SUCCEEDED


def test_new_document_enqueues_graph_rebuild_when_graph_exists(client, monkeypatch):
    base, _job = _build_and_process(client)
    monkeypatch.setattr(settings, "knowledge_graph_enabled", True)
    _add_doc(client, base["id"], content="新增的预算规则需要备案。")
    with SessionLocal() as db:
        job = graph.latest_graph_job(db, base["id"])
        assert job is not None
        assert job.status == graph.JOB_PENDING
        assert job.total_documents == 2


def test_graph_search_expands_one_neighbor_hop(client):
    base = _create_base(client)
    _add_doc(client, base["id"], content="甲方公司需要乙方公司。")
    _add_doc(client, base["id"], content="乙方公司关联丙方公司。")

    async def chain(db, *, model, filename, ordinal, text):
        if "甲方公司" in text:
            entities = (
                graph_extract.ChunkEntity(name="甲方公司", type="organization", description=""),
                graph_extract.ChunkEntity(name="乙方公司", type="organization", description=""),
            )
            relation = graph_extract.ChunkRelation(source="甲方公司", target="乙方公司", label="需要", strength=8)
        else:
            entities = (
                graph_extract.ChunkEntity(name="乙方公司", type="organization", description=""),
                graph_extract.ChunkEntity(name="丙方公司", type="organization", description=""),
            )
            relation = graph_extract.ChunkRelation(source="乙方公司", target="丙方公司", label="关联", strength=7)
        return graph_extract.ChunkGraph(ordinal=ordinal, entities=entities, relations=(relation,))

    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    assert (
        asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=chain))["status"]
        == "succeeded"
    )

    with SessionLocal() as db:
        result = graph.graph_search(db, base["id"], "甲方公司", limit=8)
        facts = "\n".join(result["facts"])
        assert "甲方公司 -> 需要 -> 乙方公司" in facts
        assert "乙方公司 -> 关联 -> 丙方公司" in facts
        shallow = graph.graph_search(db, base["id"], "甲方公司", limit=8, max_hops=1)
        shallow_facts = "\n".join(shallow["facts"])
        assert "甲方公司 -> 需要 -> 乙方公司" in shallow_facts
        assert "乙方公司 -> 关联 -> 丙方公司" not in shallow_facts


def test_graph_entity_detail_api(client):
    base, _job = _build_and_process(client)
    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/graph/entities",
        params={"name": "预算管理"},
    )
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["entity"]["name"] == "预算管理"
    assert detail["relations"]
    assert detail["chunks"]

    missing = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/graph/entities",
        params={"name": "不存在的实体"},
    )
    assert missing.status_code == 404


def test_moving_document_removes_source_graph_rows(client):
    base, _job = _build_and_process(client)
    target = _create_base(client, "目标库")
    document = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents").json()["items"][0]

    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/move",
        json={"target_base_id": target["id"]},
    )
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(KnowledgeGraphEntity)
                .where(KnowledgeGraphEntity.document_id == document["id"])
            )
            or 0
        ) == 0
        assert (
            db.scalar(
                select(func.count())
                .select_from(KnowledgeGraphDocument)
                .where(KnowledgeGraphDocument.document_id == document["id"])
            )
            or 0
        ) == 0


def test_graph_facts_are_injected_into_knowledge_block(client, monkeypatch):
    base, _job = _build_and_process(client)
    monkeypatch.setattr(settings, "knowledge_graph_enabled", True)
    with SessionLocal() as db:
        block = build_knowledge_block(
            db,
            knowledge_base_ids=[base["id"]],
            agent_id="any-agent",
            query="预算管理",
        )
    assert block.graph_facts >= 1
    assert "图谱事实" in block.text


def test_graph_facts_filtered_by_document_sensitivity(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_graph_enabled", True)
    monkeypatch.setattr(settings, "sensitivity_enabled", True)
    base = _create_base(client)
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={
            "name": "密级预算文档",
            "content": "预算管理需要财务复核。",
            "sensitivity": "L3",
        },
    )
    assert response.status_code == 201, response.text
    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    assert (
        asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=_fake_extract))["status"]
        == "succeeded"
    )

    # 没有主体上限时能看到 L3 图谱事实。
    with SessionLocal() as db:
        high = build_knowledge_block(
            db,
            knowledge_base_ids=[base["id"]],
            agent_id="any-agent",
            query="预算管理",
        )
    assert high.graph_facts >= 1

    subject = f"graph-l2-{uuid4().hex}"
    with SessionLocal() as db:
        create_membership(db, subject=subject, role="developer", max_sensitivity="L2")
        db.commit()
    principal = Principal(
        key_id=subject,
        name="graph-l2-viewer",
        role="developer",
        tenant_id="default",
    )
    token = principal_var.set(principal)
    try:
        with SessionLocal() as db:
            block = build_knowledge_block(
                db,
                knowledge_base_ids=[base["id"]],
                agent_id="any-agent",
                query="预算管理",
            )
    finally:
        principal_var.reset(token)
    assert block.graph_facts == 0
    assert "图谱事实" not in block.text


def test_graph_alias_merges_entities_on_rebuild(client):
    base, _job = _build_and_process(client)
    with SessionLocal() as db:
        graph_aliases.upsert_alias(
            db,
            base_id=base["id"],
            alias_name="预算管理",
            canonical_name="预算管理部",
        )
        db.commit()
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    assert (
        asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=_fake_extract))["status"]
        == "succeeded"
    )

    with SessionLocal() as db:
        keys = set(
            db.scalars(
                select(KnowledgeGraphEntity.name_key).where(KnowledgeGraphEntity.knowledge_base_id == base["id"])
            ).all()
        )
        assert "预算管理部" in keys
        assert "预算管理" not in keys
        result = graph.graph_search(db, base["id"], "预算管理", limit=8)
        assert result["facts"]
        assert "预算管理部" in "\n".join(result["facts"])


def test_graph_alias_api_schedules_rebuild(client, monkeypatch):
    base, _job = _build_and_process(client)
    monkeypatch.setattr(settings, "knowledge_graph_enabled", True)
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/graph/aliases",
        json={"alias_name": "old-budget", "canonical_name": "budget"},
    )
    assert response.status_code == 200, response.text
    alias = response.json()
    assert alias["alias_key"] == "old-budget"
    assert alias["canonical_key"] == "budget"

    listing = client.get(f"/api/v1/knowledge-bases/{base['id']}/graph/aliases")
    assert listing.status_code == 200
    assert [item["alias_key"] for item in listing.json()] == ["old-budget"]

    with SessionLocal() as db:
        job = graph.latest_graph_job(db, base["id"])
        assert job is not None
        assert job.status == graph.JOB_PENDING

    deleted = client.delete(f"/api/v1/knowledge-bases/{base['id']}/graph/aliases/old-budget")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/v1/knowledge-bases/{base['id']}/graph/aliases").json() == []


def test_community_job_builds_community_and_global_summaries(client, monkeypatch):
    base, _job = _build_and_process(client)
    with SessionLocal() as db:
        job = graph.enqueue_community_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id

    async def fake_community(db, *, model, community):
        return f"社区摘要：{community.title}"

    async def fake_global(db, *, model, communities, summaries):
        return f"全局摘要：{len(communities)} 个社区"

    monkeypatch.setattr(graph_reports, "summarize_community", fake_community)
    monkeypatch.setattr(graph_reports, "summarize_global", fake_global)
    assert asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id))["status"] == "succeeded"

    with SessionLocal() as db:
        communities = graph_reports.list_communities(db, base["id"])
        assert {item.kind for item in communities} == {"community", "global"}
        assert all(item.summary for item in communities)
        job = db.get(KnowledgeGraphJob, job_id)
        assert job is not None
        assert job.kind == "communities"
        assert job.processed_documents == job.total_documents
        assert job.total_documents >= 2


def test_graph_surfaces_filter_documents_by_sensitivity(client, monkeypatch):
    monkeypatch.setattr(settings, "sensitivity_enabled", True)
    base = _create_base(client)
    public = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "公开手册", "content": "公开项目需要预算。", "sensitivity": "L1"},
    )
    secret = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "机密手册", "content": "机密项目涉及并购。", "sensitivity": "L3"},
    )
    assert public.status_code == 201, public.text
    assert secret.status_code == 201, secret.text

    async def extract(db, *, model, filename, ordinal, text):
        if "机密" in text:
            entities = (
                graph_extract.ChunkEntity(name="机密项目", type="project", description=""),
                graph_extract.ChunkEntity(name="并购", type="event", description=""),
            )
            relation = graph_extract.ChunkRelation(source="机密项目", target="并购", label="涉及", strength=8)
        else:
            entities = (
                graph_extract.ChunkEntity(name="公开项目", type="project", description=""),
                graph_extract.ChunkEntity(name="预算", type="concept", description=""),
            )
            relation = graph_extract.ChunkRelation(source="公开项目", target="预算", label="需要", strength=8)
        return graph_extract.ChunkGraph(ordinal=ordinal, entities=entities, relations=(relation,))

    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    assert (
        asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=extract))["status"]
        == "succeeded"
    )

    with SessionLocal() as db:
        principal = _principal_with_limit(db, "L2")
        view = graph.graph_view(db, base["id"], principal=principal)
        names = {node["name"] for node in view["nodes"]}
        assert "公开项目" in names
        assert "机密项目" not in names
        search = graph.graph_search(db, base["id"], "机密项目", principal=principal)
        assert "机密项目" not in "\n".join(search["facts"])
        assert search["chunks"] == []
        assert graph.graph_entity(db, base["id"], "机密项目", principal=principal) is None
        stats = graph.graph_stats(db, base["id"], principal=principal)
        assert stats["entities"] == 2
        assert stats["relations"] == 1
        high_view = graph.graph_view(db, base["id"])
        assert "机密项目" in {node["name"] for node in high_view["nodes"]}


def test_community_summaries_are_sensitivity_filtered_and_injected(client, monkeypatch):
    monkeypatch.setattr(settings, "sensitivity_enabled", True)
    base = _create_base(client)
    doc = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "机密手册", "content": "机密项目涉及并购。", "sensitivity": "L3"},
    )
    assert doc.status_code == 201, doc.text

    async def extract(db, *, model, filename, ordinal, text):
        return graph_extract.ChunkGraph(
            ordinal=ordinal,
            entities=(
                graph_extract.ChunkEntity(name="机密项目", type="project", description=""),
                graph_extract.ChunkEntity(name="并购", type="event", description=""),
            ),
            relations=(graph_extract.ChunkRelation(source="机密项目", target="并购", label="涉及", strength=8),),
        )

    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    assert (
        asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=extract))["status"]
        == "succeeded"
    )
    with SessionLocal() as db:
        job = graph.enqueue_community_job(db, base["id"])
        db.commit()
        community_job_id = job.id

    async def fake_community(db, *, model, community):
        return f"机密项目社区摘要：{community.title}"

    async def fake_global(db, *, model, communities, summaries):
        return "机密项目全局摘要"

    monkeypatch.setattr(graph_reports, "summarize_community", fake_community)
    monkeypatch.setattr(graph_reports, "summarize_global", fake_global)
    assert (
        asyncio.run(graph_worker.process_graph_job(community_job_id, tenant_id=tenant_id))["status"] == "succeeded"
    )

    with SessionLocal() as db:
        rows = graph_reports.list_communities(db, base["id"])
        assert {row.kind for row in rows} == {"community", "global"}
        assert all(row.sensitivity == "L3" for row in rows)
        assert graph_reports.search_communities(db, base["id"], "机密项目")
        principal = _principal_with_limit(db, "L2")
        assert graph_reports.list_communities(db, base["id"], principal=principal) == []
        assert graph_reports.search_communities(db, base["id"], "机密项目", principal=principal) == []

    monkeypatch.setattr(settings, "knowledge_graph_enabled", True)
    with SessionLocal() as db:
        high = build_knowledge_block(
            db,
            knowledge_base_ids=[base["id"]],
            agent_id="any-agent",
            query="机密项目",
        )
    assert high.community_summaries >= 1
    assert "机密项目社区摘要" in high.text
    assert any(citation["label"].startswith("C") for citation in high.citations)

    token = principal_var.set(principal)
    try:
        with SessionLocal() as db:
            low = build_knowledge_block(
                db,
                knowledge_base_ids=[base["id"]],
                agent_id="any-agent",
                query="机密项目",
            )
    finally:
        principal_var.reset(token)
    assert low.community_summaries == 0
    assert "机密项目社区摘要" not in low.text


def test_community_job_builds_multilevel_communities(client, monkeypatch):
    base = _create_base(client)
    _add_doc(client, base["id"], content="甲方需要乙方，乙方关联丙方。")

    async def extract(db, *, model, filename, ordinal, text):
        return graph_extract.ChunkGraph(
            ordinal=ordinal,
            entities=(
                graph_extract.ChunkEntity(name="甲方", type="org", description=""),
                graph_extract.ChunkEntity(name="乙方", type="org", description=""),
                graph_extract.ChunkEntity(name="丙方", type="org", description=""),
            ),
            relations=(
                graph_extract.ChunkRelation(source="甲方", target="乙方", label="需要", strength=9),
                graph_extract.ChunkRelation(source="乙方", target="丙方", label="关联", strength=5),
            ),
        )

    with SessionLocal() as db:
        job = graph.enqueue_graph_job(db, base["id"])
        db.commit()
        job_id = job.id
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
    assert (
        asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id, extractor=extract))["status"]
        == "succeeded"
    )
    with SessionLocal() as db:
        job = graph.enqueue_community_job(db, base["id"])
        db.commit()
        community_job_id = job.id

    async def fake_community(db, *, model, community):
        return f"摘要：{community.title}"

    async def fake_global(db, *, model, communities, summaries):
        return "全局摘要"

    monkeypatch.setattr(graph_reports, "summarize_community", fake_community)
    monkeypatch.setattr(graph_reports, "summarize_global", fake_global)
    assert (
        asyncio.run(graph_worker.process_graph_job(community_job_id, tenant_id=tenant_id))["status"] == "succeeded"
    )

    with SessionLocal() as db:
        rows = graph_reports.list_communities(db, base["id"])
        assert {row.level for row in rows} == {0, 1, 2}
        coarse = {row.community_key for row in rows if row.level == 1}
        fine = [row for row in rows if row.level == 2]
        assert fine
        assert all(row.parent_key in coarse for row in fine)


def test_community_job_reuses_unchanged_summaries(client, monkeypatch):
    base, _job = _build_and_process(client)
    calls = {"community": 0, "global": 0}

    async def fake_community(db, *, model, community):
        calls["community"] += 1
        return f"社区摘要：{community.title}"

    async def fake_global(db, *, model, communities, summaries):
        calls["global"] += 1
        return "全局摘要"

    monkeypatch.setattr(graph_reports, "summarize_community", fake_community)
    monkeypatch.setattr(graph_reports, "summarize_global", fake_global)
    for _ in range(2):
        with SessionLocal() as db:
            job = graph.enqueue_community_job(db, base["id"])
            db.commit()
            job_id = job.id
            tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id
        assert asyncio.run(graph_worker.process_graph_job(job_id, tenant_id=tenant_id))["status"] == "succeeded"
    assert calls == {"community": 1, "global": 1}


def test_alias_suggestions_and_merge_preview_api(client):
    base, _job = _build_and_process(client)
    suggestions = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/graph/aliases/suggestions",
        params={"name": "预算", "include_vector": "false"},
    )
    assert suggestions.status_code == 200, suggestions.text
    assert "预算管理" in [item["name"] for item in suggestions.json()]

    preview = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/graph/aliases/preview",
        json={"alias_name": "预算管理", "canonical_name": "财务复核"},
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["alias_mentions"] >= 1
    assert data["alias_relations"] >= 1
    assert data["self_loops"] >= 1
    assert data["would_create_cycle"] is False


def test_graph_search_respects_label_filter_and_vector_linking(client, monkeypatch):
    base, _job = _build_and_process(client)
    with SessionLocal() as db:
        filtered = graph.graph_search(db, base["id"], "预算管理", labels=["不存在的标签"], max_hops=1)
        assert filtered["facts"] == []
        direct = graph.graph_search(db, base["id"], "预算管理", labels=["需要"], max_hops=1)
        assert "预算管理 -> 需要 -> 财务复核" in "\n".join(direct["facts"])

    monkeypatch.setattr(settings, "knowledge_graph_vector_linking_enabled", True)

    class FakeProvider:
        def embed(self, texts):
            vectors = []
            for index, text in enumerate(texts):
                if index == 0 or "预算管理" in text:
                    vectors.append([1.0, 0.0])
                else:
                    vectors.append([0.0, 1.0])
            return vectors

    monkeypatch.setattr(
        "app.services.knowledge_base.embeddings.get_embedding_provider",
        lambda: FakeProvider(),
    )
    with SessionLocal() as db:
        linked = graph.graph_search(db, base["id"], "预算控制", limit=8)
        assert "预算管理 -> 需要 -> 财务复核" in "\n".join(linked["facts"])


def test_coreference_parser_filters_unknown_names():
    names = {"甲方公司": "甲方公司", "甲方": "甲方", "乙方公司": "乙方公司"}
    groups = graph_coref._parse_groups(
        '[{"canonical": "甲方公司", "aliases": ["甲方", "不存在"]}]',
        names,
    )
    assert groups == [
        {
            "canonical_key": "甲方公司",
            "canonical_name": "甲方公司",
            "alias_keys": ["甲方"],
            "alias_names": ["甲方"],
        }
    ]


def test_coreference_api_returns_model_groups(client, monkeypatch):
    base, _job = _build_and_process(client)

    async def fake_groups(db, base_id, *, principal=None, model=""):
        return [
            {
                "canonical_key": "预算管理",
                "canonical_name": "预算管理",
                "alias_keys": ["预算"],
                "alias_names": ["预算"],
            }
        ]

    monkeypatch.setattr(graph_coref, "suggest_groups", fake_groups)
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/graph/coreference/suggest",
        json={"model": "test-model"},
    )
    assert response.status_code == 200, response.text
    assert response.json()[0]["canonical_name"] == "预算管理"
    assert response.json()[0]["alias_names"] == ["预算"]


def test_graph_search_api_accepts_hop_and_label_filters(client):
    base, _job = _build_and_process(client)
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/graph/search",
        json={"query": "预算管理", "labels": ["需要"], "max_hops": 1, "limit": 8},
    )
    assert response.status_code == 200, response.text
    assert "预算管理 -> 需要 -> 财务复核" in "\n".join(response.json()["facts"])

    filtered = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/graph/search",
        json={"query": "预算管理", "labels": ["不存在"], "max_hops": 1},
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["facts"] == []


def test_community_api_schedules_and_lists_summaries(client, monkeypatch):
    base, _job = _build_and_process(client)
    monkeypatch.setattr(settings, "knowledge_graph_enabled", True)
    response = client.post(f"/api/v1/knowledge-bases/{base['id']}/graph/communities/build")
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["kind"] == "communities"
    assert job["status"] == "pending"

    status = client.get(f"/api/v1/knowledge-bases/{base['id']}/graph/status")
    assert status.status_code == 200
    assert status.json()["community_job"]["id"] == job["id"]

    with SessionLocal() as db:
        tenant_id = db.get(KnowledgeBase, base["id"]).tenant_id

    async def fake_community(db, *, model, community):
        return "社区摘要"

    async def fake_global(db, *, model, communities, summaries):
        return "全局摘要"

    monkeypatch.setattr(graph_reports, "summarize_community", fake_community)
    monkeypatch.setattr(graph_reports, "summarize_global", fake_global)
    asyncio.run(graph_worker.process_graph_job(job["id"], tenant_id=tenant_id))

    listing = client.get(f"/api/v1/knowledge-bases/{base['id']}/graph/communities")
    assert listing.status_code == 200, listing.text
    assert {item["kind"] for item in listing.json()} == {"community", "global"}

    search = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/graph/search",
        json={"query": "预算管理", "limit": 8},
    )
    assert search.status_code == 200, search.text
    assert search.json()["communities"]
