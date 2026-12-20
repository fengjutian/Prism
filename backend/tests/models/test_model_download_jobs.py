"""本地模型下载任务：状态机、重试、租户隔离、权限矩阵。

守住四条边界：

1. **默认关闭**：开关没开时接口一律 404（功能没开就当没有这个接口）；
2. **状态机**：enqueue → worker 消费 → succeeded / failed；
3. **重试留痕**：`retry_job` **不清零** `attempts`——重试次数要留着；
4. **租户隔离**：A 租户的任务 B 租户读不到；机器级的「已装模型目录」
   只给平台超管。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.api.v1.integrations.model_download import router as model_download_router
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.main import app
from app.models.entities import ModelDownloadJob
from app.services.identity.api_keys import ApiKeyService
from app.services.knowledge_base import onnx_download
from app.services.model_providers import download_jobs, ollama_manager
from app.services.model_providers.download_jobs import (
    JOB_FAILED,
    JOB_PENDING,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    KIND_OLLAMA,
    KIND_ONNX,
    ProgressThrottle,
    drain_download_jobs,
    enqueue_download_job,
    list_download_jobs,
    model_download_worker_loop,
    retry_job,
)
from app.services.model_providers.ollama_manager import InstalledModel, PullProgress

# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def _register_model_download_routes(client):
    """把路由挂到 app 上。

    `main.py` 由集成方统一注册路由，这里做个**幂等**兜底：
    已经挂过就跳过，免得同一个路由挂两次。
    """
    if not any(getattr(route, "path", None) == "/api/v1/model-downloads" for route in app.routes):
        app.include_router(model_download_router)


@pytest.fixture
def download_enabled(monkeypatch):
    """打开下载管理开关。"""
    monkeypatch.setattr(settings, "model_download_worker_enabled", True)


@pytest.fixture
def platform_admin_key(admin_auth):
    """造一把**平台超管**密钥（这个标记没有 API 能授予，只能直接改库）。

    显式依赖 `admin_auth`：它负责设置请求头 Authorization，
    必须在它**之后**再换成超管密钥，否则头会被盖回普通 admin。
    """

    def _factory(tenant_id: str | None = None) -> str:
        with SessionLocal() as db:
            record, raw = ApiKeyService(db).create(
                name=f"platform-{uuid4().hex[:8]}",
                role="admin",
                tenant_id=tenant_id,
            )
            record.is_platform_admin = True
            db.commit()
        return raw

    return _factory


async def _ok_puller(model_name: str, on_progress) -> None:
    """假拉取器：报两帧进度就成功。"""
    on_progress(PullProgress(status="pulling x", percent=10, total=100, completed=10))
    on_progress(PullProgress(status="success", percent=100))


async def _failing_puller(model_name: str, on_progress) -> None:
    raise AppError(ErrorCode.MODEL_PROVIDER_ERROR, "拉取失败：磁盘满了")


def _job_row(job_id: str) -> ModelDownloadJob:
    """按 id 读一行任务（**跨租户**读：断言要能看到别的租户的任务）。"""
    with SessionLocal() as db:
        row = db.scalars(
            select(ModelDownloadJob)
            .where(ModelDownloadJob.id == job_id)
            .execution_options(include_all_tenants=True)
        ).first()
        assert row is not None
        db.expunge(row)
        return row


# ---------------------------------------------------------------------------
# 状态机
# ---------------------------------------------------------------------------


def test_enqueue_creates_a_pending_job():
    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        assert job.status == JOB_PENDING
        assert job.kind == KIND_OLLAMA
        assert job.attempts == 0
        assert job.progress == 0
        assert job.error == ""


def test_worker_consumes_a_pending_job():
    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id

    processed = asyncio.run(drain_download_jobs(puller=_ok_puller))

    assert processed == [job_id]
    row = _job_row(job_id)
    assert row.status == JOB_SUCCEEDED
    assert row.progress == 100
    assert row.attempts == 1
    assert row.started_at is not None
    assert row.finished_at is not None
    assert row.error == ""


def test_failed_job_records_the_error():
    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id

    asyncio.run(drain_download_jobs(puller=_failing_puller))

    row = _job_row(job_id)
    assert row.status == JOB_FAILED
    assert "磁盘满了" in row.error
    assert row.attempts == 1
    assert row.finished_at is not None


def test_unsupported_kind_fails_the_job():
    with SessionLocal() as db:
        job = enqueue_download_job(db, kind="unknown", model_name="bge-m3")
        db.commit()
        job_id = job.id

    asyncio.run(drain_download_jobs(puller=_ok_puller))

    row = _job_row(job_id)
    assert row.status == JOB_FAILED
    assert "unknown" in row.error


def test_a_job_is_claimed_only_once():
    """两个 worker 同时看到 pending 时，只有一个能改成 running。"""
    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id

    async def run() -> tuple[list[str], list[str]]:
        first = await drain_download_jobs(puller=_ok_puller)
        second = await drain_download_jobs(puller=_ok_puller)
        return first, second

    first, second = asyncio.run(run())
    assert first == [job_id]
    assert second == []
    assert _job_row(job_id).attempts == 1


# ---------------------------------------------------------------------------
# 重试：attempts 必须留着
# ---------------------------------------------------------------------------


def test_retry_keeps_attempts_and_the_next_run_increments_it():
    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id

    asyncio.run(drain_download_jobs(puller=_failing_puller))
    assert _job_row(job_id).attempts == 1

    with SessionLocal() as db:
        row = db.get(ModelDownloadJob, job_id)
        assert row is not None
        retry_job(db, row)
        db.commit()
        # 重排队**不改**重试次数：连着失败三次和第一次就失败，性质不同。
        assert row.status == JOB_PENDING
        assert row.attempts == 1
        assert row.error == ""
        assert row.finished_at is None

    asyncio.run(drain_download_jobs(puller=_ok_puller))
    row = _job_row(job_id)
    assert row.status == JOB_SUCCEEDED
    assert row.attempts == 2


# ---------------------------------------------------------------------------
# 进度回写节流
# ---------------------------------------------------------------------------


def test_progress_throttle_writes_on_a_bigger_jump():
    throttle = ProgressThrottle(min_interval_seconds=2.0, min_delta=5)
    assert throttle.should_write(0, now=0.0) is True
    assert throttle.should_write(3, now=0.1) is False
    assert throttle.should_write(5, now=0.1) is True
    # 百分比跳得不够，但隔够了时间 → 也写
    assert throttle.should_write(6, now=2.5) is True


def test_progress_writes_are_throttled_during_a_pull(monkeypatch):
    """一帧写一次库会把 SQLite 写锁抢爆：限频之后写入次数要远小于帧数。"""
    calls: list[int] = []
    original = download_jobs._write_progress

    def spy(db, job_id: str, percent: int) -> None:
        calls.append(percent)
        original(db, job_id, percent)

    monkeypatch.setattr(download_jobs, "_write_progress", spy)

    async def burst_puller(model_name: str, on_progress) -> None:
        for step in range(50):
            on_progress(PullProgress(status="pulling", percent=step, total=100, completed=step))
        on_progress(PullProgress(status="success", percent=100))

    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id

    asyncio.run(drain_download_jobs(puller=burst_puller))

    assert len(calls) < 20
    row = _job_row(job_id)
    assert row.status == JOB_SUCCEEDED
    assert row.progress == 100


# ---------------------------------------------------------------------------
# 租户隔离
# ---------------------------------------------------------------------------


def test_jobs_are_isolated_between_tenants():
    from app.core.tenancy import reset_tenant, set_tenant

    token = set_tenant("tenant-a")
    try:
        with SessionLocal() as db:
            job = enqueue_download_job(db, model_name="qwen2.5:7b")
            db.commit()
            job_id = job.id
    finally:
        reset_tenant(token)

    token = set_tenant("tenant-b")
    try:
        with SessionLocal() as db:
            assert list_download_jobs(db) == []
            # 别的租户按 id 取也取不到（ORM 层统一施加租户过滤）
            assert db.get(ModelDownloadJob, job_id) is None
    finally:
        reset_tenant(token)

    token = set_tenant("tenant-a")
    try:
        with SessionLocal() as db:
            assert [row.id for row in list_download_jobs(db)] == [job_id]
    finally:
        reset_tenant(token)


def test_worker_processes_jobs_of_every_tenant():
    from app.core.tenancy import reset_tenant, set_tenant

    ids: list[str] = []
    for tenant in ("tenant-a", "tenant-b"):
        token = set_tenant(tenant)
        try:
            with SessionLocal() as db:
                job = enqueue_download_job(db, model_name="qwen2.5:7b")
                db.commit()
                ids.append(job.id)
        finally:
            reset_tenant(token)

    processed = asyncio.run(drain_download_jobs(puller=_ok_puller))

    assert sorted(processed) == sorted(ids)
    for job_id in ids:
        assert _job_row(job_id).status == JOB_SUCCEEDED


# ---------------------------------------------------------------------------
# worker 入口
# ---------------------------------------------------------------------------


def test_worker_loop_does_nothing_when_disabled(monkeypatch):
    """开关没开就立刻返回，不空转。"""
    monkeypatch.setattr(settings, "model_download_worker_enabled", False)
    asyncio.run(model_download_worker_loop())


def test_stale_running_jobs_are_requeued():
    """上次进程中断时卡在 running 的任务，启动时要重新排队。"""
    from app.models.entities import now_utc

    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id
        row = db.get(ModelDownloadJob, job_id)
        assert row is not None
        row.status = JOB_RUNNING
        row.started_at = now_utc() - timedelta(hours=7)
        db.commit()

    download_jobs._requeue_stale_running_jobs()

    row = _job_row(job_id)
    assert row.status == JOB_PENDING
    assert row.started_at is None


def test_recent_running_job_is_not_stolen_by_another_replica():
    from app.models.entities import now_utc

    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id
        row = db.get(ModelDownloadJob, job_id)
        assert row is not None
        row.status = JOB_RUNNING
        row.started_at = now_utc()
        db.commit()

    download_jobs._requeue_stale_running_jobs()

    row = _job_row(job_id)
    assert row.status == JOB_RUNNING


def test_recent_heartbeat_protects_a_long_running_job():
    from app.models.entities import now_utc

    with SessionLocal() as db:
        job = enqueue_download_job(db, model_name="qwen2.5:7b")
        db.commit()
        job_id = job.id
        row = db.get(ModelDownloadJob, job_id)
        assert row is not None
        row.status = JOB_RUNNING
        row.started_at = now_utc() - timedelta(hours=7)
        row.heartbeat_at = now_utc()
        db.commit()

    download_jobs._requeue_stale_running_jobs()

    row = _job_row(job_id)
    assert row.status == JOB_RUNNING


# ---------------------------------------------------------------------------
# 接口：默认关闭
# ---------------------------------------------------------------------------


def test_endpoints_are_hidden_when_the_feature_is_off(client):
    assert client.get("/api/v1/model-downloads").status_code == 404
    response = client.post("/api/v1/model-downloads", json={"model_name": "qwen2.5:7b"})
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 接口：权限矩阵
# ---------------------------------------------------------------------------


def test_tenant_admin_can_enqueue_and_list(client, download_enabled):
    response = client.post("/api/v1/model-downloads", json={"model_name": "qwen2.5:7b"})
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == JOB_PENDING
    assert body["model_name"] == "qwen2.5:7b"
    assert body["attempts"] == 0
    assert body["progress"] == 0

    listing = client.get("/api/v1/model-downloads")
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [body["id"]]


def test_developer_cannot_enqueue(client, download_enabled, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('developer')}"
    response = client.post("/api/v1/model-downloads", json={"model_name": "qwen2.5:7b"})
    assert response.status_code == 403


def test_viewer_can_read_but_not_enqueue(client, download_enabled, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    assert client.get("/api/v1/model-downloads").status_code == 200
    response = client.post("/api/v1/model-downloads", json={"model_name": "qwen2.5:7b"})
    assert response.status_code == 403


def test_tenant_admin_cannot_touch_the_machine_catalog(client, download_enabled):
    """已装模型是全租户共享的，普通租户管理员看不到也删不掉。"""
    assert client.get("/api/v1/model-downloads/ollama/models").status_code == 403
    response = client.delete("/api/v1/model-downloads/ollama/models?name=qwen2.5:7b")
    assert response.status_code == 403


def test_platform_admin_can_list_and_delete_installed_models(
    client, download_enabled, platform_admin_key, monkeypatch
):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    deleted: list[str] = []

    async def fake_list(*, transport=None, base_url=None, timeout=None):
        return [InstalledModel(name="qwen2.5:7b", size_bytes=42, digest="sha256:x")]

    async def fake_delete(model, *, transport=None, base_url=None, timeout=None):
        deleted.append(model)

    monkeypatch.setattr(ollama_manager, "list_installed_models", fake_list)
    monkeypatch.setattr(ollama_manager, "delete_model", fake_delete)

    listing = client.get("/api/v1/model-downloads/ollama/models")
    assert listing.status_code == 200, listing.text
    assert [item["name"] for item in listing.json()] == ["qwen2.5:7b"]

    response = client.delete("/api/v1/model-downloads/ollama/models?name=qwen2.5:7b")
    assert response.status_code == 204, response.text
    assert deleted == ["qwen2.5:7b"]


# ---------------------------------------------------------------------------
# 接口：入参与状态
# ---------------------------------------------------------------------------


def test_invalid_model_name_is_rejected(client, download_enabled):
    response = client.post("/api/v1/model-downloads", json={"model_name": "../escape"})
    assert response.status_code == 422


def test_unsupported_kind_is_rejected(client, download_enabled):
    response = client.post("/api/v1/model-downloads", json={"model_name": "bge-m3", "kind": "onnx"})
    assert response.status_code == 422


def test_retry_only_works_on_failed_jobs(client, download_enabled):
    created = client.post("/api/v1/model-downloads", json={"model_name": "qwen2.5:7b"}).json()

    conflict = client.post(f"/api/v1/model-downloads/{created['id']}/retry")
    assert conflict.status_code == 409

    with SessionLocal() as db:
        row = db.get(ModelDownloadJob, created["id"])
        assert row is not None
        row.status = JOB_FAILED
        row.error = "拉取失败"
        db.commit()

    retried = client.post(f"/api/v1/model-downloads/{created['id']}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == JOB_PENDING
    assert retried.json()["error"] == ""


def test_unknown_job_is_404(client, download_enabled):
    assert client.get("/api/v1/model-downloads/does-not-exist").status_code == 404
    response = client.post("/api/v1/model-downloads/does-not-exist/retry")
    assert response.status_code == 404


def test_jobs_are_isolated_between_tenants_over_http(client, download_enabled, tenant_key):
    created = client.post("/api/v1/model-downloads", json={"model_name": "qwen2.5:7b"}).json()

    other = tenant_key("tenant-download")
    headers = {"Authorization": f"Bearer {other}"}

    listing = client.get("/api/v1/model-downloads", headers=headers)
    assert listing.status_code == 200
    assert listing.json() == []

    # 别的租户按 id 取也取不到（404，不泄露「这个 id 存在」）
    detail = client.get(f"/api/v1/model-downloads/{created['id']}", headers=headers)
    assert detail.status_code == 404

    retry = client.post(f"/api/v1/model-downloads/{created['id']}/retry", headers=headers)
    assert retry.status_code == 404


def test_listing_is_filterable_by_status(client, download_enabled):
    client.post("/api/v1/model-downloads", json={"model_name": "qwen2.5:7b"})

    pending = client.get("/api/v1/model-downloads?status=pending")
    assert len(pending.json()) == 1
    failed = client.get("/api/v1/model-downloads?status=failed")
    assert failed.json() == []


def test_onnx_catalog_lists_the_curated_model(client, download_enabled):
    response = client.get("/api/v1/model-downloads/onnx/catalog")
    assert response.status_code == 200, response.text
    models = response.json()
    assert [item["name"] for item in models] == ["bge-small-zh-v1.5"]
    assert models[0]["license"] == "MIT"
    assert {item["filename"] for item in models[0]["files"]} == {"model.onnx", "tokenizer.json"}


def test_onnx_catalog_model_can_be_enqueued(client, download_enabled):
    response = client.post(
        "/api/v1/model-downloads",
        json={"kind": KIND_ONNX, "model_name": "bge-small-zh-v1.5"},
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["kind"] == KIND_ONNX
    assert body["model_name"] == "bge-small-zh-v1.5"


def test_onnx_job_uses_the_onnx_downloader(monkeypatch, download_enabled):
    called: list[str] = []

    async def fake_download(name: str, on_progress) -> None:
        called.append(name)
        on_progress(PullProgress(status="done", percent=100))

    monkeypatch.setattr(onnx_download, "download_model", fake_download)
    with SessionLocal() as db:
        job = enqueue_download_job(db, kind=KIND_ONNX, model_name="bge-small-zh-v1.5")
        db.commit()
        job_id = job.id

    asyncio.run(drain_download_jobs(puller=_ok_puller))

    row = _job_row(job_id)
    assert called == ["bge-small-zh-v1.5"]
    assert row.status == JOB_SUCCEEDED
    assert row.progress == 100
