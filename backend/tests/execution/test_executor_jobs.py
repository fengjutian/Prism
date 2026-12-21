from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select

from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import ExecutorJob
from app.services.execution import executor_jobs


def payload() -> dict:
    return {
        "tool_name": "run_shell",
        "runtime": "shell",
        "command": "echo hi",
        "image": "python:3.12-slim",
        "timeout_seconds": 5.0,
        "require_offline": True,
    }


def test_queued_job_can_be_cancelled_idempotently(client):
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            job = executor_jobs.enqueue(db, payload())
            first = executor_jobs.request_cancel(db, job)
            second = executor_jobs.request_cancel(db, first)
            assert first.status == executor_jobs.CANCELLED
            assert second.status == executor_jobs.CANCELLED
            assert second.cancel_requested is True
    finally:
        reset_tenant(token)


def test_worker_claims_and_persists_result(client, monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    class FakeClient:
        async def run(self, **_kwargs):
            return SimpleNamespace(
                job_id="rust-job",
                status="succeeded",
                exit_code=0,
                stdout="hi\n",
                stderr="",
                duration_ms=3,
                artifacts=[],
                workspace_dir=Path(workspace),
            )

    monkeypatch.setattr(executor_jobs, "ExecutorClient", FakeClient)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            job_id = executor_jobs.enqueue(db, payload()).id
    finally:
        reset_tenant(token)

    asyncio.run(executor_jobs.process_job(job_id, "default", "worker-a"))

    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            job = db.get(ExecutorJob, job_id)
            assert job is not None
            assert job.status == executor_jobs.SUCCEEDED
            assert job.result["stdout"] == "hi\n"
            assert job.owner == ""
            assert job.attempts == 1
    finally:
        reset_tenant(token)


def test_atomic_claim_allows_only_one_worker(client):
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            job_id = executor_jobs.enqueue(db, payload()).id
    finally:
        reset_tenant(token)

    assert executor_jobs._claim(job_id, "default", "worker-a") is True
    assert executor_jobs._claim(job_id, "default", "worker-b") is False

    with SessionLocal() as db:
        row = db.scalar(
            select(ExecutorJob)
            .where(ExecutorJob.id == job_id)
            .execution_options(include_all_tenants=True)
        )
        assert row is not None and row.owner == "worker-a"


def test_running_job_observes_cross_process_cancel(client, monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    class SlowClient:
        async def run(self, **_kwargs):
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

    monkeypatch.setattr(executor_jobs, "ExecutorClient", SlowClient)
    monkeypatch.setattr(executor_jobs.settings, "executor_job_heartbeat_seconds", 0.1)
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            job_id = executor_jobs.enqueue(db, payload()).id
    finally:
        reset_tenant(token)

    async def scenario():
        worker = asyncio.create_task(executor_jobs.process_job(job_id, "default", "worker-a"))
        await asyncio.wait_for(started.wait(), timeout=2)
        token = set_tenant("default")
        try:
            with SessionLocal() as db:
                executor_jobs.request_cancel(db, db.get(ExecutorJob, job_id))
        finally:
            reset_tenant(token)
        await asyncio.wait_for(worker, timeout=2)

    asyncio.run(scenario())
    assert cancelled.is_set()
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            assert db.get(ExecutorJob, job_id).status == executor_jobs.CANCELLED
    finally:
        reset_tenant(token)


def test_executor_job_api_submit_get_and_cancel(client, admin_auth):
    settings_token = (
        executor_jobs.settings.executor_enabled,
        executor_jobs.settings.executor_job_worker_enabled,
    )
    executor_jobs.settings.executor_enabled = True
    executor_jobs.settings.executor_job_worker_enabled = True
    try:
        body = client.post("/api/v1/executor-jobs", json=payload()).json()
    finally:
        (
            executor_jobs.settings.executor_enabled,
            executor_jobs.settings.executor_job_worker_enabled,
        ) = settings_token
    assert body["status"] == "queued"
    job_id = body["id"]

    assert client.get(f"/api/v1/executor-jobs/{job_id}").json()["id"] == job_id
    cancelled = client.post(f"/api/v1/executor-jobs/{job_id}/cancel").json()
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_requested"] is True
