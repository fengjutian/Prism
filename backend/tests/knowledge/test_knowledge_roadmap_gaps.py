"""知识库路线图补齐项：按库配置、分块预览、标签筛选、按需自动检索与按库原件保留。"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import KnowledgeDocument
from app.services.conversations.conversation_knowledge import build_knowledge_block
from app.services.knowledge_base import originals
from app.services.storage import get_storage_backend

DOC = "预算管理的第一条原则是先冻结非必要支出。任何超过五万元的采购都需要财务复核。"


def _create_base(client, name: str = "配置测试", **extra) -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def _add_doc(client, base_id: str, content: str = DOC, name: str = "手册") -> dict:
    response = client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents",
        json={"name": name, "content": content},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, base_id: str, filename: str, data: bytes) -> dict:
    response = client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents/upload",
        files={"file": (filename, data, "text/plain")},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture(autouse=True)
def clean_original_storage():
    get_storage_backend().delete_prefix("knowledge")
    yield
    get_storage_backend().delete_prefix("knowledge")


# ---------------------------------------------------------------------------
# 按库切块配置与预览
# ---------------------------------------------------------------------------


def test_per_base_chunk_settings_are_used_and_can_be_previewed(client):
    base = _create_base(client, chunk_size=120, chunk_overlap=0)
    assert base["chunk_size"] == 120
    assert base["chunk_overlap"] == 0

    content = "# 第一章\n" + "甲" * 300 + "\n## 预算\n" + "乙" * 300
    preview = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/chunk-preview",
        json={"content": content},
    )
    assert preview.status_code == 200, preview.text
    items = preview.json()
    assert items
    assert all(len(item["text"]) <= 120 for item in items)
    sections = {item["section"] for item in items}
    assert "第一章" in sections
    assert "第一章 > 预算" in sections

    document = _add_doc(client, base["id"], content=content)
    chunks = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/chunks",
        params={"limit": 100},
    ).json()["items"]
    assert all(len(chunk["text"]) <= 120 for chunk in chunks)
    assert {chunk["section"] for chunk in chunks} == sections


def test_chunk_preview_respects_updated_settings(client):
    base = _create_base(client)
    content = "甲" * 900
    before = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/chunk-preview",
        json={"content": content},
    ).json()
    updated = client.patch(
        f"/api/v1/knowledge-bases/{base['id']}",
        json={"chunk_size": 150, "chunk_overlap": 0},
    )
    assert updated.status_code == 200, updated.text
    after = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/chunk-preview",
        json={"content": content},
    ).json()
    assert len(after) > len(before)
    assert all(len(item["text"]) <= 150 for item in after)


# ---------------------------------------------------------------------------
# 文档标签与检索筛选
# ---------------------------------------------------------------------------


def test_document_tags_and_metadata_filters(client):
    base = _create_base(client)
    document = _add_doc(client, base["id"], name="预算手册")

    patched = client.patch(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/metadata",
        json={"tags": ["财务", "2026", "财务"], "source": "内网"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["tags"] == ["财务", "2026"]

    fetched = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}")
    assert fetched.json()["tags"] == ["财务", "2026"]

    def search(filters):
        response = client.post(
            f"/api/v1/knowledge-bases/{base['id']}/search",
            json={"query": "预算管理", "filters": filters},
        )
        assert response.status_code == 200, response.text
        return response.json()

    assert search({"tags": ["财务"], "name_contains": "预算"})["count"] >= 1
    assert search({"tags": ["财务", "2026"]})["count"] >= 1
    assert search({"tags": ["不存在"]})["count"] == 0
    assert search({"name_contains": "排期"})["count"] == 0


# ---------------------------------------------------------------------------
# 按库自动检索
# ---------------------------------------------------------------------------


def test_auto_retrieve_disabled_still_lists_base_but_does_not_inject(client):
    base = _create_base(client, auto_retrieve=False)
    _add_doc(client, base["id"])
    with SessionLocal() as db:
        block = build_knowledge_block(
            db,
            knowledge_base_ids=[base["id"]],
            agent_id="any-agent",
            query="预算管理的第一条原则",
        )
    assert block.text == ""
    assert block.hits == 0
    assert base["id"] in block.directory


def test_auto_retrieve_enabled_is_the_default(client):
    base = _create_base(client)
    _add_doc(client, base["id"])
    with SessionLocal() as db:
        block = build_knowledge_block(
            db,
            knowledge_base_ids=[base["id"]],
            agent_id="any-agent",
            query="预算管理的第一条原则",
        )
    assert "冻结非必要支出" in block.text
    assert block.hits >= 1


# ---------------------------------------------------------------------------
# 短文档全文注入
# ---------------------------------------------------------------------------


def test_short_document_is_injected_as_full_text_without_retrieval(client):
    base = _create_base(client, full_text_max_chars=1000)
    _add_doc(client, base["id"])
    with SessionLocal() as db:
        block = build_knowledge_block(
            db,
            knowledge_base_ids=[base["id"]],
            agent_id="any-agent",
            query="完全不相关的问题",
        )
    assert "预算管理" in block.text
    assert "[F1]" in block.text
    assert block.full_text_docs == 1
    assert block.citations[0]["label"] == "F1"


def test_full_text_limit_falls_back_to_retrieval(client):
    base = _create_base(client, full_text_max_chars=10)
    _add_doc(client, base["id"])
    with SessionLocal() as db:
        block = build_knowledge_block(
            db,
            knowledge_base_ids=[base["id"]],
            agent_id="any-agent",
            query="预算管理的第一条原则",
        )
    assert block.full_text_docs == 0
    assert "[K1]" in block.text
    assert "冻结非必要支出" in block.text


# ---------------------------------------------------------------------------
# 外部知识库推送式增量同步
# ---------------------------------------------------------------------------


def test_external_document_sync_is_idempotent_and_updates_in_place(client):
    base = _create_base(client)
    path = f"/api/v1/knowledge-bases/{base['id']}/external/documents/ext-1"
    first = client.put(
        path,
        json={
            "name": "外部预算文档",
            "content": "预算管理的第一条原则是先冻结非必要支出。",
            "external_source": "crm",
            "tags": ["外部"],
        },
    )
    assert first.status_code == 200, first.text
    created = first.json()
    assert created["status"] == "created"

    unchanged = client.put(
        path,
        json={
            "name": "外部预算文档",
            "content": "预算管理的第一条原则是先冻结非必要支出。",
            "external_source": "crm",
        },
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json() == {"document_id": created["document_id"], "status": "unchanged"}

    updated = client.put(
        path,
        json={
            "name": "外部预算文档",
            "content": "预算管理的第一条原则是冻结非必要支出，并保留应急金。",
            "external_source": "crm",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["document_id"] == created["document_id"]
    assert updated.json()["status"] == "updated"

    listing = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/external/documents",
        params={"external_source": "crm"},
    )
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == created["document_id"]

    hit = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        json={"query": "保留应急金"},
    ).json()
    assert hit["count"] >= 1

    removed = client.delete(
        f"/api/v1/knowledge-bases/{base['id']}/external/documents/ext-1",
        params={"external_source": "crm"},
    )
    assert removed.status_code == 204
    missing = client.put(path, json={"name": "新的", "content": "新内容", "external_source": "crm"})
    assert missing.status_code == 200


def test_external_documents_are_scoped_by_source(client):
    base = _create_base(client)
    path = f"/api/v1/knowledge-bases/{base['id']}/external/documents/shared-id"
    one = client.put(path, json={"name": "A", "content": "来源 A 的内容", "external_source": "a"})
    two = client.put(path, json={"name": "B", "content": "来源 B 的内容", "external_source": "b"})
    assert one.status_code == 200 and two.status_code == 200
    assert one.json()["document_id"] != two.json()["document_id"]


# ---------------------------------------------------------------------------
# 按库原件保留
# ---------------------------------------------------------------------------


def test_per_base_keep_originals_can_enable_over_global_off(client):
    base = _create_base(client, keep_originals=True)
    document = _upload(client, base["id"], "预算.txt", DOC.encode())
    assert document["has_original"] is True
    with SessionLocal() as db:
        row = db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == document["id"]))
        assert row is not None
        assert row.original_key.startswith("knowledge/")
        assert row.original_sha256


def test_per_base_keep_originals_can_disable_over_global_on(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_keep_originals", True)
    base = _create_base(client, keep_originals=False)
    document = _upload(client, base["id"], "预算.txt", DOC.encode())
    assert document["has_original"] is False
    with SessionLocal() as db:
        row = db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == document["id"]))
        assert row is not None
        assert row.original_key == ""
    assert originals.enabled() is True
