"""Persistent sandbox jobs: submit, inspect, wait, and cancel by job ID."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import INVOKE_TOOLS, READ
from app.models.entities import ExecutorJob
from app.services.execution.executor_jobs import TERMINAL, enqueue, request_cancel

router = APIRouter(prefix="/api/v1/executor-jobs", tags=["executor-jobs"])


class ExecutorJobInput(BaseModel):
    tool_name: str = Field(min_length=1, max_length=120)
    runtime: Literal["shell", "python"] = "shell"
    command: str = Field(min_length=1, max_length=200_000)
    image: str = Field(min_length=1, max_length=500)
    timeout_seconds: float = Field(gt=0, le=3600)
    require_offline: bool = False
    disconnect_policy: Literal["continue", "cancel"] = "continue"


class ExecutorJobRead(BaseModel):
    id: str
    status: str
    result: dict[str, Any] | None
    error_code: str
    error: str
    cancel_requested: bool
    disconnect_policy: str
    owner: str
    attempts: int
    created_at: datetime | None
    started_at: datetime | None
    heartbeat_at: datetime | None
    finished_at: datetime | None


def _read(job: ExecutorJob) -> ExecutorJobRead:
    return ExecutorJobRead(
        id=job.id,
        status=job.status,
        result=job.result,
        error_code=job.error_code,
        error=job.error,
        cancel_requested=job.cancel_requested,
        disconnect_policy=job.disconnect_policy,
        owner=job.owner,
        attempts=job.attempts,
        created_at=job.created_at,
        started_at=job.started_at,
        heartbeat_at=job.heartbeat_at,
        finished_at=job.finished_at,
    )


def _get(db: Session, job_id: str) -> ExecutorJob:
    job = db.get(ExecutorJob, job_id)
    if job is None:
        raise AppError(ErrorCode.NOT_FOUND, "执行任务不存在", status_code=404)
    return job


@router.get("", response_model=list[ExecutorJobRead])
def list_jobs(
    job_status: Annotated[str | None, Query(alias="status", max_length=24)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    _principal=Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    query = select(ExecutorJob).order_by(ExecutorJob.created_at.desc()).limit(limit)
    if job_status:
        query = query.where(ExecutorJob.status == job_status)
    return [_read(job) for job in db.scalars(query).all()]


@router.post("", response_model=ExecutorJobRead, status_code=status.HTTP_202_ACCEPTED)
async def create_job(
    payload: ExecutorJobInput,
    request: Request,
    wait_seconds: Annotated[float, Query(ge=0, le=300)] = 0,
    _principal=Depends(require_permission(INVOKE_TOOLS)),
    db: Session = Depends(get_db),
):
    if not settings.executor_enabled or not settings.executor_job_worker_enabled:
        raise AppError(
            ErrorCode.NOT_FOUND,
            "持久化执行器 worker 未启用",
            status_code=404,
        )
    values = payload.model_dump(exclude={"disconnect_policy"})
    if payload.timeout_seconds > settings.executor_timeout_seconds:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"timeout_seconds 不能超过执行器上限 {settings.executor_timeout_seconds:g}",
            status_code=422,
        )
    job = enqueue(db, values, disconnect_policy=payload.disconnect_policy)
    if wait_seconds <= 0:
        return _read(job)

    deadline = asyncio.get_running_loop().time() + wait_seconds
    while asyncio.get_running_loop().time() < deadline:
        if await request.is_disconnected():
            if payload.disconnect_policy == "cancel":
                request_cancel(db, _get(db, job.id))
            break
        await asyncio.sleep(0.25)
        db.expire_all()
        job = _get(db, job.id)
        if job.status in TERMINAL:
            break
    return _read(job)


@router.get("/{job_id}", response_model=ExecutorJobRead)
def get_job(
    job_id: str,
    _principal=Depends(require_permission(READ)),
    db: Session = Depends(get_db),
):
    return _read(_get(db, job_id))


@router.post("/{job_id}/cancel", response_model=ExecutorJobRead)
def cancel_job(
    job_id: str,
    _principal=Depends(require_permission(INVOKE_TOOLS)),
    db: Session = Depends(get_db),
):
    return _read(request_cancel(db, _get(db, job_id)))
