"""知识库索引队列：排队 → 后台索引 → 失败可见 → 可重试。

这里测的是**队列语义**，不是解析器本身（解析器在 test_knowledge_upload.py
和 test_office_parsing.py 里）。重点：

- 上传成功 ≠ 可检索（pending → ready）；
- 失败要**看得见**（index_status / index_error），不是静默丢文件；
- 失败能**重试**，而且重试用的是同一份原件；
- 重试**不产生重复块**；
- 进程重启后没做完的任务**会被接着做**（任务持久化在库里）；
- 跨租户的任务也要能被 worker 处理到。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import KnowledgeChunk
from app.services.knowledge_base import index_jobs
from app.services.knowledge_base.index_worker import (
    _requeue_stale_running_jobs,
    drain_index_jobs,
    index_worker_loop,
)
from app.services.knowledge_base.ocr import OcrProvider

TEXT = "预算管理的第一条原则是先冻结非必要支出。超过五万元的采购需要财务复核。"


def _drain() -> None:
    asyncio.run(drain_index_jobs())


def _create_base(client, name: str = "队列测试") -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, base_id: str, filename: str, data: bytes, headers: dict | None = None):
    return client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents/upload",
        files={"file": (filename, data, "application/octet-stream")},
        headers=headers or {},
    )


@pytest.fixture(autouse=True)
def clean_staging():
    """每个用例前后清空暂存目录——否则上个用例的原件会漏到下个用例。"""
    root = index_jobs.staging_root()
    if root.exists():
        for path in root.iterdir():
            if path.is_file():
                path.unlink()
    yield
    if root.exists():
        for path in root.iterdir():
            if path.is_file():
                path.unlink()


class FakeOcr:
    """假装 OCR 引擎：返回固定文本。

    按**页**返回，和真实 provider 的协议一致——worker 是按页把
    OCR 结果和文本层的页拼回去的。
    """

    name = "fake"

    def __init__(self, text: str = "扫描件识别出来的内容：机房在杭州。") -> None:
        self._text = text

    def ocr(self, filename: str, data: bytes, pages: list[int] | None = None) -> dict[int, str]:
        if pages is None:
            return {0: self._text}
        return dict.fromkeys(pages, self._text)


def _fake_scanned_pdf(monkeypatch) -> None:
    """装一个「抽不出文本」的 PDF 读取器——模拟扫描件。"""

    class FakePage:
        def extract_text(self):
            return ""

    class FakeReader:
        def __init__(self, _data):
            self.pages = [FakePage()]

    monkeypatch.setattr("pypdf.PdfReader", FakeReader)


# ---------------------------------------------------------------------------
# 队列语义
# ---------------------------------------------------------------------------


def test_upload_queues_the_document(client):
    base = _create_base(client)
    response = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))
    assert response.status_code == 201, response.text

    body = response.json()
    assert body["index_status"] == "pending"
    assert client.get(f"/api/v1/knowledge-bases/{base['id']}").json()["document_counts"]["pending"] == 1

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    assert jobs["total"] == 1
    assert jobs["items"][0]["status"] == "pending"
    assert jobs["items"][0]["filename"] == "手册.txt"


def test_worker_marks_document_ready(client):
    base = _create_base(client)
    document = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8")).json()

    _drain()

    refreshed = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert refreshed["index_status"] == "ready"
    assert refreshed["chunk_count"] >= 1

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    assert jobs["items"][0]["status"] == "succeeded"
    assert jobs["items"][0]["attempts"] == 1
    assert jobs["items"][0]["chunk_count"] >= 1


def test_pending_job_survives_in_the_database(client):
    """任务存在**库里**而不是内存里——所以进程重启后下一轮轮询能接着做。"""
    base = _create_base(client)
    document = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8")).json()

    # 此刻还没���任何 worker 处理过：任务作为一行躺在库里，状态是 pending
    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    assert jobs["total"] == 1
    assert jobs["items"][0]["status"] == "pending"
    assert jobs["items"][0]["attempts"] == 0

    # 后来的某一轮轮询把它处理掉
    _drain()

    refreshed = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert refreshed["index_status"] == "ready"


def test_worker_startup_recovers_interrupted_job(client):
    from app.db.session import SessionLocal
    from app.models.entities import IndexJob, now_utc

    base = _create_base(client)
    upload = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))
    assert upload.status_code == 201, upload.text
    jobs_url = f"/api/v1/knowledge-bases/{base['id']}/index-jobs"
    job_id = client.get(jobs_url).json()["items"][0]["id"]
    with SessionLocal() as db:
        job = db.get(IndexJob, job_id)
        job.status = "running"
        job.started_at = now_utc() - timedelta(hours=2)
        job.attempts = 1
        db.commit()

    async def run_first_tick():
        task = asyncio.create_task(index_worker_loop())
        # 解析与 OCR 在线程里跑（不能占住事件循环），所以这里要**等它做完**
        # 再取消：一次 sleep(0) 只会把 worker 推进到「已认领、正在解析」，
        # 任务会停在 running，而不是跑完。
        for _ in range(200):
            await asyncio.sleep(0.05)
            with SessionLocal() as db:
                current = db.get(IndexJob, job_id)
            if current is not None and current.status == "succeeded":
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_first_tick())

    result = client.get(jobs_url).json()["items"][0]
    assert result["status"] == "succeeded"
    assert result["attempts"] == 2
    assert result["chunk_count"] >= 1


def test_recent_running_job_is_not_stolen_by_another_replica(client):
    from app.db.session import SessionLocal
    from app.models.entities import IndexJob, now_utc

    base = _create_base(client)
    _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))
    job_id = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()["items"][0]["id"]
    with SessionLocal() as db:
        job = db.get(IndexJob, job_id)
        job.status = "running"
        job.started_at = now_utc()
        db.commit()

    _requeue_stale_running_jobs()

    with SessionLocal() as db:
        job = db.get(IndexJob, job_id)
        assert job is not None
        assert job.status == "running"


def test_already_claimed_job_is_skipped(client):
    """任务被别的 worker 认领后（status=running），这一轮不能重复处理。

    没有这道闸，两个 worker 会各写一遍块，而知识库的 chunk_count 会被加成两倍。
    """
    from app.db.session import SessionLocal
    from app.models.entities import IndexJob

    base = _create_base(client)
    document = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8")).json()

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    job_id = jobs["items"][0]["id"]
    with SessionLocal() as db:
        job = db.get(IndexJob, job_id)
        job.status = "running"
        db.commit()

    _drain()

    with SessionLocal() as db:
        job = db.get(IndexJob, job_id)
        assert job.status == "running"
        assert job.attempts == 0

    refreshed = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert refreshed["index_status"] == "pending"


def test_text_import_stays_synchronous(client):
    """纯文本没有慢的那一步——入队只会让用户多等一轮，没有收益。"""
    base = _create_base(client)
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents",
        json={"name": "手写", "content": TEXT},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["index_status"] == "ready"
    assert body["chunk_count"] >= 1

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    assert jobs["total"] == 0


# ---------------------------------------------------------------------------
# 失败可见 + 可重试
# ---------------------------------------------------------------------------


def test_failure_is_visible_on_the_document(client):
    base = _create_base(client)
    document = _upload(client, base["id"], "broken.xlsx", b"binary").json()

    _drain()

    refreshed = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert refreshed["index_status"] == "failed"
    assert refreshed["index_error"]
    path = f"/api/v1/knowledge-bases/{base['id']}"
    assert client.get(path).json()["document_counts"]["failed"] == 1
    failed_page = client.get(path + "/documents?failed_only=true").json()
    assert [item["id"] for item in failed_page["items"]] == [document["id"]]

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    assert jobs["items"][0]["status"] == "failed"
    assert jobs["items"][0]["error"]


def test_failed_job_can_be_retried_with_the_same_file(client, monkeypatch):
    """用户装好 OCR 引擎后重试——要能用同一份原件，不能让人重新上传。"""
    # 这一条测的是「引擎不可用 → 装了引擎 → 重试」，所以先把引擎关掉，
    # 免得本机装了本地引擎就走到另一条分支上去。
    monkeypatch.setattr(settings, "knowledge_ocr_provider", "disabled")
    base = _create_base(client)
    _fake_scanned_pdf(monkeypatch)
    document = _upload(client, base["id"], "scan.pdf", b"%PDF-1.4 fake").json()

    _drain()

    failed = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert failed["index_status"] == "failed"
    assert "OCR" in failed["index_error"]

    # 这次 OCR 引擎可用
    monkeypatch.setattr(
        "app.services.knowledge_base.index_worker.get_ocr_provider",
        lambda: FakeOcr(),
    )
    response = client.post(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/reindex")
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"

    _drain()

    retried = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert retried["index_status"] == "ready"
    assert retried["chunk_count"] >= 1

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    # 重试是**原地重排**同一个任务，不是新建一条——attempts 留着，
    # 「失败过几次」这件事本身就是信息。
    assert jobs["total"] == 1
    assert jobs["items"][0]["status"] == "succeeded"
    assert jobs["items"][0]["attempts"] == 2


def test_retry_keeps_attempt_count(client, monkeypatch):
    """连着失败两次的任务，attempts 要能看出来——它和第一次失败不是一回事。"""
    base = _create_base(client)
    _fake_scanned_pdf(monkeypatch)
    document = _upload(client, base["id"], "scan.pdf", b"%PDF-1.4 fake").json()

    _drain()
    client.post(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/reindex")
    _drain()

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    failed_jobs = [job for job in jobs["items"] if job["status"] == "failed"]
    assert failed_jobs
    assert max(job["attempts"] for job in failed_jobs) >= 2


def test_text_update_keeps_published_index_and_recovers_failed_draft(client, monkeypatch):
    from app.services.knowledge_base import index_worker

    base = _create_base(client)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    old = "Alphaold budget policy."
    new = "Betanew warranty policy."
    document = client.post(root + "/documents", json={"name": "Policy", "content": old}).json()
    assert document["editable_text"] is True
    path = f"{root}/documents/{document['id']}"
    current = client.get(path + "/text").json()
    assert current["content"] == old
    payload = {"revision": current["revision"], "content": new}
    original_chunks = client.get(path + "/chunks").json()["items"]

    queued = client.put(path + "/text", json=payload)
    assert queued.status_code == 202, queued.text
    assert client.put(path + "/text", json=payload).status_code == 409
    assert client.get(path + "/text").json()["content"] == old
    assert client.get(path + "/chunks").json()["items"] == original_chunks

    replace = index_worker.replace_document_chunks

    def fail_after_write(*args, **kwargs):
        replace(*args, **kwargs)
        raise RuntimeError("simulated indexing failure")

    monkeypatch.setattr(index_worker, "replace_document_chunks", fail_after_write)
    _drain()
    failed = client.get(path + "/text").json()
    assert failed["content"] == old and failed["draft_content"] == new
    assert client.get(path + "/chunks").json()["items"] == original_chunks
    assert client.get(path).json()["update_status"] == "failed"

    monkeypatch.setattr(index_worker, "replace_document_chunks", replace)
    retry = client.post(path + "/reindex")
    assert retry.status_code == 202, retry.text
    assert retry.json()["id"] == queued.json()["id"]
    _drain()
    published = client.get(path + "/text").json()
    assert published["content"] == new and published["draft_content"] is None
    assert client.get(path + "/chunks").json()["items"][0]["id"] != original_chunks[0]["id"]
    assert client.post(root + "/search", json={"query": "Betanew"}).json()["count"] == 1
    assert client.post(root + "/search", json={"query": "Alphaold"}).json()["count"] == 0
    assert client.put(path + "/text", json=payload).status_code == 409

    uploaded = _upload(client, base["id"], "external.txt", b"Uploaded file").json()
    assert client.get(f"{root}/documents/{uploaded['id']}/text").status_code == 409


def test_replacement_keeps_published_chunks_until_success_and_retries_same_file(client, monkeypatch):
    from app.services.knowledge_base import index_worker

    base = _create_base(client)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    document = client.post(
        root + "/documents",
        json={
            "name": "Policy",
            "content": "Alphaold retention period is twelve months.",
        },
    ).json()
    path = f"{root}/documents/{document['id']}"

    def search(query):
        return client.post(root + "/search", json={"query": query}).json()["hits"]

    old = search("Alphaold")[0]
    old_source = f"{path}/passages/{old['seq']}"
    with SessionLocal() as old_chunk:
        chunk_id = old_chunk.query(KnowledgeChunk.id).filter_by(document_id=document["id"]).scalar()
    upload = {"files": {"file": ("updated.txt", b"Betanew warranty lasts three years.", "text/plain")}}
    queued = client.post(path + "/replace", **upload)
    assert queued.status_code == 202, queued.text
    assert client.post(path + "/replace", **upload).status_code == 409
    assert client.get(path).json()["update_status"] == "pending"
    assert client.get(root).json()["document_counts"]["updating"] == 1
    assert search("Alphaold")[0]["text"] == old["text"]
    assert client.get(old_source, params={"chunk_id": chunk_id}).status_code == 200

    original = index_worker.replace_document_chunks

    def fail_after_write(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("simulated late indexing failure")

    monkeypatch.setattr(index_worker, "replace_document_chunks", fail_after_write)
    _drain()
    status = client.get(path).json()
    assert status["index_status"] == "ready"
    assert status["update_status"] == "failed"
    assert client.get(root).json()["document_counts"]["update_failed"] == 1
    assert client.get(root + "/documents?failed_only=true").json()["total"] == 1
    assert search("Alphaold")[0]["text"] == old["text"]
    assert client.get(old_source, params={"chunk_id": chunk_id}).status_code == 200

    monkeypatch.setattr(index_worker, "replace_document_chunks", original)
    retry = client.post(path + "/reindex")
    assert retry.status_code == 202
    assert retry.json()["id"] == queued.json()["id"]
    _drain()
    status = client.get(path).json()
    assert status["index_status"] == "ready"
    assert status["update_status"] == ""
    assert "Betanew" in search("Betanew")[0]["text"]
    assert client.get(old_source, params={"chunk_id": chunk_id}).status_code == 404


def test_retained_original_tracks_successful_document_version(client, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_retain_originals", True)
    base = _create_base(client)
    old = b"Original warranty text."
    doc = _upload(client, base["id"], "original.txt", old).json()
    path = f"/api/v1/knowledge-bases/{base['id']}/documents/{doc['id']}"
    original_url = path + "/original"
    assert client.get(original_url).status_code == 404
    _drain()
    assert client.get(original_url).content == old

    assert client.post(path + "/replace", files={"file": ("bad.xlsx", b"invalid")}).status_code == 202
    _drain()
    assert client.get(original_url).content == old

    new = b"Updated warranty text."
    assert client.post(path + "/replace", files={"file": ("updated.txt", new)}).status_code == 202
    _drain()
    assert client.get(original_url).content == new
    assert client.post(path + "/reindex").status_code == 202
    _drain()
    response = client.get(original_url)
    assert response.content == new
    assert "updated.txt" in response.headers["content-disposition"]

    assert client.delete(path).status_code == 204
    assert client.get(original_url).status_code == 404


def test_pdf_passages_preserve_page_numbers_after_ocr(client, monkeypatch):
    from app.services.knowledge_base import index_worker, parsing

    def extract(_data):
        raise parsing.NeedsOcrError("missing text", pages=[1, 2], page_texts={0: "Cover text"})

    monkeypatch.setattr(index_worker, "extract_pdf_pages", extract)
    monkeypatch.setattr(index_worker, "get_ocr_provider", lambda: FakeOcr())
    base = _create_base(client)
    document = _upload(client, base["id"], "mixed.pdf", b"%PDF-1.4 example").json()
    _drain()
    url = f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/passages/1"
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert [row["page_number"] for row in response.json()] == [1, 2, 3]
    assert response.json()[0]["text"] == "Cover text"


def test_pdf_original_preview_preserves_attachment_and_mime_type(client, monkeypatch):
    from app.services.knowledge_base import index_worker

    monkeypatch.setattr(settings, "knowledge_retain_originals", True)
    monkeypatch.setattr(index_worker, "_extract_job_text", lambda *_: "Extracted PDF text.")
    base = _create_base(client)
    document = _upload(client, base["id"], "policy.pdf", b"%PDF-1.4 example").json()
    _drain()
    url = f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/original"
    assert client.get(url).headers["content-type"] == "application/octet-stream"
    preview = client.get(url, params={"preview": "true"})
    assert preview.headers["content-type"] == "application/pdf"
    assert preview.headers["content-disposition"].startswith("attachment")
    assert preview.content == b"%PDF-1.4 example"


def test_remote_embedding_search_retrieves_without_lexical_overlap(client, monkeypatch):
    import httpx

    from app.services.knowledge_base import remote_embedding

    base = _create_base(client)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    for name, content in [("first", "旧版运维手册"), ("second", "另一份制度")]:
        assert client.post(root + "/documents", json={"name": name, "content": content}).status_code == 201
    with SessionLocal() as session:
        originals = dict(session.query(KnowledgeChunk.id, KnowledgeChunk.embedding).all())

    monkeypatch.setattr(settings, "knowledge_embedding_backend", "remote")
    monkeypatch.setattr(settings, "knowledge_remote_embedding_base_url", "https://embedding.example/v1")
    monkeypatch.setattr(settings, "knowledge_remote_embedding_api_key", "test-key")
    monkeypatch.setattr(settings, "knowledge_remote_embedding_model", "test-model")
    monkeypatch.setattr(settings, "knowledge_remote_embedding_dimension", 2)

    requests = []
    fail = True

    def respond(request):
        import json

        assert request.url.path == "/v1/embeddings"
        assert request.headers["Authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert body["model"] == "test-model"
        if fail:
            return httpx.Response(503)
        requests.extend(body["input"])
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i, "embedding": [-4, 3] if value == "OPS-2026" else [3, 4]}
                    for i, value in enumerate(body["input"])
                ]
            },
        )

    real_client = httpx.Client
    monkeypatch.setattr(
        remote_embedding.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    assert client.post(root + "/reindex").status_code == 502
    with SessionLocal() as session:
        assert dict(session.query(KnowledgeChunk.id, KnowledgeChunk.embedding).all()) == originals
    fail = False
    rebuilt = client.post(root + "/reindex")
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["chunk_count"] == 2
    with SessionLocal() as session:
        assert dict(session.query(KnowledgeChunk.id, KnowledgeChunk.embedding).all()) == {
            chunk_id: [0.6, 0.8] for chunk_id in originals
        }
    requests.clear()
    monkeypatch.setattr(settings, "knowledge_ranking", "hybrid")
    text = "差旅报销流程 OPS-2026"
    assert _upload(client, base["id"], "policy.txt", text.encode()).status_code == 201
    _drain()
    query = "费用核销步骤"
    result = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": query})
    assert result.status_code == 200, result.text
    assert text in {hit["text"] for hit in result.json()["hits"]}
    assert requests == [text, query]
    assert "diagnostics" not in result.json()
    exact = client.post(root + "/search", json={"query": "OPS-2026", "include_diagnostics": True})
    assert exact.status_code == 200, exact.text
    assert [hit["text"] for hit in exact.json()["hits"]] == [text]
    diag = exact.json()["diagnostics"]
    assert diag["hits"] == [{"keyword_rank": 1}]
    assert (diag["scanned_chunks"], diag["keyword_candidates"], diag["semantic_candidates"]) == (3, 1, 0)
    assert diag["scan_truncated"] is False

    monkeypatch.setattr(settings, "knowledge_max_scan_chunks", 1)
    capped = client.post(root + "/search", json={"query": query, "include_diagnostics": True}).json()
    assert capped["diagnostics"]["scanned_chunks"] == 1
    assert capped["diagnostics"]["scan_truncated"] is True


def test_reindex_does_not_duplicate_chunks(client):
    """重新索引必须先删旧块——否则同一句话会被召回两次。"""
    base = _create_base(client)
    document = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8")).json()
    _drain()

    first = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    client.post(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/reindex")
    _drain()

    second = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert second["chunk_count"] == first["chunk_count"]

    hits = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "预算"}).json()
    texts = [hit["text"] for hit in hits["hits"]]
    assert len(texts) == len(set(texts))


# ---------------------------------------------------------------------------
# 原件的生命周期
# ---------------------------------------------------------------------------


def test_source_file_is_deleted_after_success(client):
    base = _create_base(client)
    _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))
    _drain()

    root = index_jobs.staging_root()
    assert root.exists()
    assert list(root.iterdir()) == []


def test_source_file_is_kept_after_failure(client):
    """失败时留着原件——用户可能装好 OCR 引擎后重试同一份文件。"""
    base = _create_base(client)
    _upload(client, base["id"], "broken.xlsx", b"binary")
    _drain()

    root = index_jobs.staging_root()
    assert root.exists()
    assert len(list(root.iterdir())) == 1


def test_staging_path_traversal_is_rejected():
    """暂存文件名会从数据库回到磁盘路径上，必须当成不可信输入。"""
    for bad in ("../evil", "a/b", "a\\b", "..", ""):
        with pytest.raises(ValueError):
            index_jobs.resolve_source(bad)


def test_referenced_source_is_not_cleaned_up(client):
    """还在队列里等重试的任务，原件不能被「清理孤儿」清掉。"""
    from app.db.session import SessionLocal

    base = _create_base(client)
    _upload(client, base["id"], "broken.xlsx", b"binary")
    _drain()

    root = index_jobs.staging_root()
    assert len(list(root.iterdir())) == 1
    with SessionLocal() as db:
        assert index_jobs.cleanup_orphan_sources(db) == 0
    assert len(list(root.iterdir())) == 1


def test_unreferenced_source_is_cleaned_up(client):
    """任务已经不在库里的原件没有价值，清掉。"""
    from app.db.session import SessionLocal

    index_jobs.stage_source("orphan.txt", b"x")
    root = index_jobs.staging_root()
    assert len(list(root.iterdir())) == 1

    with SessionLocal() as db:
        # 直接改文件时间，模拟「放了很久」
        path = next(root.iterdir())
        path.touch()
        import os

        old = path.stat().st_mtime - index_jobs.ORPHAN_SOURCE_TTL_SECONDS - 60
        os.utime(path, (old, old))
        removed = index_jobs.cleanup_orphan_sources(db)

    assert removed == 1
    assert list(root.iterdir()) == []


# ---------------------------------------------------------------------------
# 跨租户
# ---------------------------------------------------------------------------


def test_worker_processes_other_tenants_jobs(client, tenant_key):
    """worker 是全局的——别的租户排的任务也得被处理到。"""
    other = tenant_key("tenant-index")
    headers = {"Authorization": f"Bearer {other}"}

    base = client.post("/api/v1/knowledge-bases", json={"name": "别的租户"}, headers=headers).json()
    response = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"), headers=headers)
    assert response.status_code == 201, response.text

    _drain()

    refreshed = client.get(
        f"/api/v1/knowledge-bases/{base['id']}/documents/{response.json()['id']}",
        headers=headers,
    ).json()
    assert refreshed["index_status"] == "ready"
    assert refreshed["chunk_count"] >= 1


def test_document_deletion_removes_its_jobs(client):
    """SQLite 不强制外键——删文档必须显式清掉它的任务，否则 worker 会去处理一个不存在的文档。"""
    base = _create_base(client)
    document = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8")).json()

    response = client.delete(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}")
    assert response.status_code == 204

    jobs = client.get(f"/api/v1/knowledge-bases/{base['id']}/index-jobs").json()
    assert jobs["total"] == 0


# ---------------------------------------------------------------------------
# OCR 引擎状态
# ---------------------------------------------------------------------------


def test_ocr_status_endpoint_reports_disabled_engine(client, monkeypatch):
    # 默认引擎是 auto（本机装了依赖就用本地引擎），这条专门测 disabled 分支。
    monkeypatch.setattr(settings, "knowledge_ocr_provider", "disabled")
    response = client.get("/api/v1/knowledge-ocr-status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "disabled"
    assert body["available"] is False
    assert "OCR" in body["detail"]


def test_scanned_pdf_fails_with_actionable_message(client, monkeypatch):
    """没装 OCR 引擎时，报错要告诉用户**怎么装**，而不是「失败了」。"""
    monkeypatch.setattr(settings, "knowledge_ocr_provider", "disabled")
    _fake_scanned_pdf(monkeypatch)
    base = _create_base(client)
    document = _upload(client, base["id"], "scan.pdf", b"%PDF-1.4 fake").json()

    _drain()

    refreshed = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").json()
    assert refreshed["index_status"] == "failed"
    assert "OCR" in refreshed["index_error"]


def test_ocr_provider_protocol_is_satisfied():
    """FakeOcr 和真 provider 走同一个协议——测试替身不会走偏。"""
    assert isinstance(FakeOcr(), OcrProvider)
