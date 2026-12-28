"""Persistent executor queue with leases, heartbeats, cancellation, and crash recovery."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import socket
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.core.tenancy import reset_tenant, set_tenant
from app.db.result import affected_rows
from app.db.session import SessionLocal
from app.models.entities import ExecutorJob, now_utc
from app.services.execution.executor_client import ExecutorClient, _executor_command

logger = logging.getLogger(__name__)

QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCEL_REQUESTED = "cancel_requested"
CANCELLED = "cancelled"
TERMINAL = {SUCCEEDED, FAILED, CANCELLED}


def enqueue(db: Session, payload: dict[str, Any], *, disconnect_policy: str = "continue") -> ExecutorJob:
    policy = disconnect_policy.strip().lower()
    if policy not in {"continue", "cancel"}:
        raise ValueError("disconnect_policy must be continue or cancel")
    job = ExecutorJob(payload=payload, disconnect_policy=policy)
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def request_cancel(db: Session, job: ExecutorJob) -> ExecutorJob:
    # Use the database state, not the caller's possibly stale ORM snapshot.
    queued = ExecutorJob.status == QUEUED
    db.execute(
        update(ExecutorJob)
        .where(ExecutorJob.id == job.id, ExecutorJob.status.in_([QUEUED, RUNNING]))
        .values(
            cancel_requested=True,
            status=case((queued, CANCELLED), else_=CANCEL_REQUESTED),
            finished_at=case((queued, now_utc()), else_=ExecutorJob.finished_at),
        )
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.refresh(job)
    return job


def _claim(job_id: str, tenant_id: str, owner: str) -> bool:
    token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            now = db.scalar(select(func.current_timestamp())) or now_utc()
            expires = now + timedelta(seconds=max(5.0, settings.executor_job_lease_seconds))
            result = db.execute(
                update(ExecutorJob)
                .where(
                    ExecutorJob.id == job_id,
                    ExecutorJob.status == QUEUED,
                    ExecutorJob.cancel_requested.is_(False),
                    ExecutorJob.attempts < max(1, settings.executor_job_max_attempts),
                )
                .values(
                    status=RUNNING,
                    owner=owner,
                    started_at=now,
                    heartbeat_at=now,
                    lease_expires_at=expires,
                    attempts=ExecutorJob.attempts + 1,
                )
            )
            db.commit()
            return affected_rows(result) == 1
    finally:
        reset_tenant(token)


def _heartbeat(job_id: str, tenant_id: str, owner: str) -> bool:
    token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            now = db.scalar(select(func.current_timestamp())) or now_utc()
            expires = now + timedelta(seconds=max(5.0, settings.executor_job_lease_seconds))
            renewed = db.execute(
                update(ExecutorJob)
                .where(
                    ExecutorJob.id == job_id,
                    ExecutorJob.owner == owner,
                    ExecutorJob.status == RUNNING,
                    ExecutorJob.cancel_requested.is_(False),
                    ExecutorJob.lease_expires_at > now,
                )
                .values(heartbeat_at=now, lease_expires_at=expires)
            )
            db.commit()
            return affected_rows(renewed) != 1
    finally:
        reset_tenant(token)


def _finish(
    job_id: str,
    tenant_id: str,
    owner: str,
    *,
    status: str,
    result: dict[str, Any] | None = None,
    error_code: str = "",
    error: str = "",
) -> None:
    token = set_tenant(tenant_id)
    try:
        with SessionLocal() as db:
            owned = update(ExecutorJob).where(
                ExecutorJob.id == job_id,
                ExecutorJob.owner == owner,
                ExecutorJob.status.in_([RUNNING, CANCEL_REQUESTED]),
                ExecutorJob.lease_expires_at > db.scalar(select(func.current_timestamp())),
            )
            completed = db.execute(
                owned.where(ExecutorJob.cancel_requested.is_(False)).values(
                    status=status,
                    result=result,
                    error_code=error_code[:80],
                    error=error[:1000],
                    owner="",
                    lease_expires_at=None,
                    heartbeat_at=now_utc(),
                    finished_at=now_utc(),
                )
            )
            if affected_rows(completed) == 0:
                db.execute(
                    owned.where(ExecutorJob.cancel_requested.is_(True)).values(
                        status=CANCELLED,
                        result=None,
                        error_code="cancelled",
                        error="任务已取消",
                        owner="",
                        lease_expires_at=None,
                        heartbeat_at=now_utc(),
                        finished_at=now_utc(),
                    )
                )
            db.commit()
    finally:
        reset_tenant(token)


async def process_job(job_id: str, tenant_id: str, owner: str) -> None:
    # A stale task must never match a later claim, even in the same worker process.
    owner = f"{owner[:160]}:{uuid4().hex}"
    if not _claim(job_id, tenant_id, owner):
        return
    token = set_tenant(tenant_id)
    workspace = None
    task: asyncio.Task | None = None
    try:
        with SessionLocal() as db:
            job = db.scalar(
                select(ExecutorJob).where(
                    ExecutorJob.id == job_id,
                    ExecutorJob.owner == owner,
                    ExecutorJob.lease_expires_at > func.current_timestamp(),
                )
            )
            if job is None:
                return
            if job.cancel_requested:
                _finish(job_id, tenant_id, owner, status=CANCELLED)
                return
            payload = dict(job.payload or {})
        task = asyncio.create_task(ExecutorClient().run(**payload), name=f"executor-job-{job_id}")
        interval = max(0.5, min(settings.executor_job_heartbeat_seconds, settings.executor_job_lease_seconds / 2))
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=interval)
            if done:
                break
            try:
                lost = await asyncio.to_thread(_heartbeat, job_id, tenant_id, owner)
            except Exception:
                # A failed renewal must not leave the executor running unobserved.
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    workspace = (await task).workspace_dir
                raise
            if lost:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    workspace = (await task).workspace_dir
                _finish(job_id, tenant_id, owner, status=CANCELLED, error_code="cancelled", error="任务已取消")
                return
        run = await task
        workspace = run.workspace_dir
        _finish(
            job_id,
            tenant_id,
            owner,
            status=SUCCEEDED if run.status == "succeeded" else FAILED,
            result={
                "job_id": run.job_id,
                "status": run.status,
                "exit_code": run.exit_code,
                "stdout": run.stdout,
                "stderr": run.stderr,
                "duration_ms": run.duration_ms,
                "artifacts": [{"path": item.path, "size": item.size} for item in run.artifacts],
                "artifacts_discarded": bool(run.artifacts),
            },
        )
    except asyncio.CancelledError:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                workspace = (await task).workspace_dir
        raise
    except AppError as exc:
        _finish(job_id, tenant_id, owner, status=FAILED, error_code=str(exc.code), error=exc.message)
    except Exception as exc:
        logger.exception("executor job failed", extra={"fields": {"job_id": job_id}})
        _finish(job_id, tenant_id, owner, status=FAILED, error_code="executor_error", error=str(exc))
    finally:
        reset_tenant(token)
        if workspace is not None:
            shutil.rmtree(workspace, ignore_errors=True)


def _recover_stale() -> None:
    with SessionLocal() as db:
        now = db.scalar(select(func.current_timestamp()))
        db.execute(
            update(ExecutorJob)
            .where(
                ExecutorJob.status.in_([RUNNING, CANCEL_REQUESTED]),
                or_(ExecutorJob.lease_expires_at.is_(None), ExecutorJob.lease_expires_at <= now),
            )
            .values(
                status=QUEUED,
                owner="",
                started_at=None,
                heartbeat_at=None,
                lease_expires_at=None,
            )
            .execution_options(include_all_tenants=True)
        )
        db.execute(
            update(ExecutorJob)
            .where(
                ExecutorJob.status == QUEUED,
                ExecutorJob.attempts >= max(1, settings.executor_job_max_attempts),
            )
            .values(
                status=FAILED,
                error_code="lease_exhausted",
                error="worker 多次失联，任务已停止自动重试",
                finished_at=now,
            )
            .execution_options(include_all_tenants=True)
        )
        # Cancel requests survive crashes and must not be executed after recovery.
        db.execute(
            update(ExecutorJob)
            .where(ExecutorJob.status == QUEUED, ExecutorJob.cancel_requested.is_(True))
            .values(status=CANCELLED, finished_at=now)
            .execution_options(include_all_tenants=True)
        )
        db.commit()


async def _cleanup_expired_containers() -> None:
    command = [*_executor_command(), "--cleanup"]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
    if process.returncode != 0:
        logger.warning(
            "executor container cleanup failed",
            extra={"fields": {"stderr": stderr.decode("utf-8", "replace")[:300]}},
        )
    else:
        logger.debug("executor container cleanup completed", extra={"fields": {"result": stdout.decode()[:300]}})


async def executor_job_worker_loop() -> None:
    if not settings.executor_job_worker_enabled:
        return
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
    running: set[asyncio.Task] = set()
    last_cleanup = 0.0
    last_recovery = 0.0
    _recover_stale()
    try:
        while True:
            try:
                completed = {task for task in running if task.done()}
                if completed:
                    await asyncio.gather(*completed, return_exceptions=True)
                    running.difference_update(completed)
                capacity = max(1, settings.executor_max_concurrency) - len(running)
                if capacity > 0:
                    with SessionLocal() as db:
                        rows = db.scalars(
                            select(ExecutorJob)
                            .where(ExecutorJob.status == QUEUED, ExecutorJob.cancel_requested.is_(False))
                            .order_by(ExecutorJob.created_at)
                            .limit(capacity)
                            .execution_options(include_all_tenants=True)
                        ).all()
                        due = [(row.id, row.tenant_id) for row in rows]
                    for job_id, tenant_id in due:
                        running.add(asyncio.create_task(process_job(job_id, tenant_id, owner)))
                loop_time = asyncio.get_running_loop().time()
                if loop_time - last_recovery >= max(2.0, settings.executor_job_lease_seconds / 2):
                    last_recovery = loop_time
                    await asyncio.to_thread(_recover_stale)
                if loop_time - last_cleanup >= max(10.0, settings.executor_job_cleanup_seconds):
                    last_cleanup = loop_time
                    with contextlib.suppress(Exception):
                        await _cleanup_expired_containers()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("executor worker tick failed")
            await asyncio.sleep(max(0.2, settings.executor_job_worker_tick_seconds))
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
