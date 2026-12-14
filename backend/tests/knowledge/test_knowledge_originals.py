"""知识库原件的保留、下载与清理（`KNOWLEDGE_KEEP_ORIGINALS`）。

四条边界：

1. **默认关**：不上传原件，行为与从前逐字节一致；
2. **开了才存**：落存储后端、记 sha256，`has_original` 如实回给前端；
3. **下载优先给保留的那份**（暂存区可能会被清理，不能把「下载」建在它上面）；
4. **文档/知识库删掉时原件一起清**，不留永久泄漏。
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import KnowledgeDocument
from app.services.knowledge_base import originals
from app.services.knowledge_base.index_jobs import latest_job_for_document
from app.services.knowledge_base.index_worker import drain_index_jobs
from app.services.storage import get_storage_backend

TEXT = "预算管理的第一条原则是先冻结非必要支出。超过五万元的采购需要财务复核。"


def _create_base(client, name: str = "原件测试") -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, base_id: str, filename: str, data: bytes, content_type: str = "text/plain"):
    return client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents/upload",
        files={"file": (filename, data, content_type)},
    )


def _drain() -> None:
    import asyncio

    asyncio.run(drain_index_jobs())


def _document(document_id: str) -> KnowledgeDocument:
    with SessionLocal() as db:
        document = db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == document_id))
        assert document is not None
        return document


@pytest.fixture(autouse=True)
def clean_original_storage():
    """业务表会被 `clean_tables` 清空，但存储后端（artifact_dir）是会话级共享的。"""
    get_storage_backend().delete_prefix("knowledge")
    yield
    get_storage_backend().delete_prefix("knowledge")


@pytest.fixture
def keep_originals(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_keep_originals", True)


def _stored_keys() -> list[str]:
    return get_storage_backend().list_keys("knowledge/")


# ---------------------------------------------------------------------------
# 1. 默认关
# ---------------------------------------------------------------------------


def test_originals_are_not_kept_by_default(client):
    base = _create_base(client)
    body = _upload(client, base["id"], "a.txt", TEXT.encode("utf-8")).json()

    assert body["has_original"] is False
    assert _document(body["id"]).original_key == ""
    assert _stored_keys() == []


# ---------------------------------------------------------------------------
# 2. 打开后保留
# ---------------------------------------------------------------------------


def test_upload_keeps_the_original_when_enabled(client, keep_originals):
    base = _create_base(client)
    data = TEXT.encode("utf-8")

    body = _upload(client, base["id"], "预算.txt", data).json()

    assert body["has_original"] is True
    assert body["original_name"] == "预算.txt"
    assert body["original_size"] == len(data)

    document = _document(body["id"])
    assert document.original_key.startswith("knowledge/")
    assert get_storage_backend().read_bytes(document.original_key) == data
    assert document.original_sha256 == originals.digest("预算.txt", data)


def test_each_document_gets_its_own_key_even_with_identical_content(client, keep_originals):
    """两份相同内容：key 里含 document_id，互不覆盖（删一份不会带走另一份）。"""
    base = _create_base(client)
    data = TEXT.encode("utf-8")

    first = _upload(client, base["id"], "a.txt", data).json()
    second = _upload(client, base["id"], "b.txt", data).json()

    assert len(_stored_keys()) == 2
    assert _document(second["id"]).original_key != _document(first["id"]).original_key


# ---------------------------------------------------------------------------
# 3. 下载
# ---------------------------------------------------------------------------


def test_download_prefers_the_retained_original(client, keep_originals):
    base = _create_base(client)
    data = TEXT.encode("utf-8")
    document_id = _upload(client, base["id"], "a.txt", data).json()["id"]

    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document_id}/original",
        params={"preview": "1"},
    )

    assert response.status_code == 200, response.text
    assert response.content == data


def test_download_falls_back_to_a_legacy_staging_file(client):
    """老文档（保留开关关闭、但索引任务还挂着暂存文件）照旧能下载。"""
    from app.services.knowledge_base.index_jobs import stage_source

    base = _create_base(client)
    data = TEXT.encode("utf-8")
    document_id = _upload(client, base["id"], "a.txt", data).json()["id"]
    _drain()
    staged = stage_source("a.txt", data)
    with SessionLocal() as db:
        job = latest_job_for_document(db, document_id)
        job.source_path = staged
        db.commit()

    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document_id}/original",
        params={"preview": "1"},
    )

    assert response.status_code == 200
    assert response.content == data


def test_download_is_404_when_neither_original_nor_staging_file_is_left(client):
    """没保留原件、索引成功后暂存文件已被清掉 → 404，不能假装成功。"""
    base = _create_base(client)
    document_id = _upload(client, base["id"], "a.txt", TEXT.encode("utf-8")).json()["id"]
    _drain()

    response = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document_id}/original",
        params={"preview": "1"},
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 4. 清理
# ---------------------------------------------------------------------------


def test_deleting_the_document_removes_the_original(client, keep_originals):
    base = _create_base(client)
    document_id = _upload(client, base["id"], "a.txt", TEXT.encode("utf-8")).json()["id"]
    assert _stored_keys() != []

    response = client.delete(f"/api/v1/knowledge-bases/{base['id']}/documents/{document_id}")

    assert response.status_code == 204, response.text
    assert _stored_keys() == []


def test_original_cleanup_failure_logs_document_id(caplog):
    class UnavailableStorage:
        def delete(self, key):
            raise OSError("storage details")

    document = KnowledgeDocument(id="doc-test", original_key="knowledge/private-key")
    originals.delete(document, backend=UnavailableStorage())

    assert document.original_key == ""
    record = next(record for record in caplog.records if record.name == originals.__name__)
    assert record.fields == {"document_id": "doc-test", "error_type": "OSError"}
    assert "private-key" not in record.getMessage()
    assert record.exc_info is None


def test_deleting_the_base_removes_all_originals(client, keep_originals):
    base = _create_base(client)
    _upload(client, base["id"], "a.txt", TEXT.encode("utf-8"))
    _upload(client, base["id"], "b.md", b"# b\n\nbody")
    assert len(_stored_keys()) == 2

    response = client.delete(f"/api/v1/knowledge-bases/{base['id']}")

    assert response.status_code == 204, response.text
    assert _stored_keys() == []


def test_replace_swaps_the_original(client, keep_originals):
    base = _create_base(client)
    first = TEXT.encode("utf-8")
    document_id = _upload(client, base["id"], "a.txt", first).json()["id"]
    _drain()

    second = "新的正文内容。".encode()
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{document_id}/replace",
        files={"file": ("a.txt", second, "text/plain")},
    )

    assert response.status_code == 202, response.text
    document = _document(document_id)
    assert get_storage_backend().read_bytes(document.original_key) == second
    assert document.original_sha256 == hashlib.sha256(b"a.txt\0" + second).hexdigest()
    assert len(_stored_keys()) == 1


# ---------------------------------------------------------------------------
# 5. 重新索引：暂存区没了也能从原件重建
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("original_available", [True, False])
def test_reindex_restages_the_retained_original(client, keep_originals, original_available, monkeypatch, caplog):
    """重新索引优先读取保留原件，读取失败时记录诊断并用现有文本重切。"""
    base = _create_base(client)
    document_id = _upload(client, base["id"], "a.txt", TEXT.encode("utf-8")).json()["id"]
    _drain()
    with SessionLocal() as db:
        assert latest_job_for_document(db, document_id).source_path == ""

    if not original_available:

        def fail_read(document):
            raise OSError("storage details")

        monkeypatch.setattr(originals, "read", fail_read)

    response = client.post(f"/api/v1/knowledge-bases/{base['id']}/documents/{document_id}/reindex")

    assert response.status_code == 202, response.text
    job = response.json()
    assert job["status"] == "pending"
    assert job["input_source"] == ("original_file" if original_available else "existing_text")
    with SessionLocal() as db:
        assert bool(latest_job_for_document(db, document_id).source_path) is original_available

    if not original_available:
        record = next(
            record for record in caplog.records if "Original document unavailable for reindex" in record.message
        )
        assert record.fields == {"document_id": document_id, "error_type": "OSError"}
        assert record.exc_info is None

    _drain()
    assert _document(document_id).index_status == "ready"
    history = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs", params={"limit": 1})
    assert history.status_code == 200, history.text
    recorded = history.json()["items"][0]
    assert recorded["id"] == job["id"]
    assert recorded["status"] == "succeeded"
    assert recorded["input_source"] == job["input_source"]
