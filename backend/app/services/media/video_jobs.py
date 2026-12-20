"""Async media jobs: create, submit, poll and persist generated videos."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import MediaJob
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.governance import sensitivity
from app.services.governance.task_budget import settle_video_task_budget
from app.services.media import video_provider

logger = logging.getLogger(__name__)

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"


def create_job(
    db: Session,
    *,
    prompt: str,
    model: str,
    run_id: str | None,
    agent_id: str | None,
    conversation_id: str | None,
    invocation_id: str | None,
    sensitivity_level: str,
) -> MediaJob:
    job = MediaJob(
        kind="video",
        provider="http",
        model=model,
        prompt=prompt,
        status=STATUS_QUEUED,
        run_id=run_id,
        agent_id=agent_id,
        conversation_id=conversation_id,
        invocation_id=invocation_id,
        sensitivity=sensitivity_level,
    )
    db.add(job)
    db.flush()
    return job


def _fail(job: MediaJob, message: str) -> None:
    job.status = STATUS_FAILED
    job.error = message[:2000]
    job.finished_at = datetime.now(UTC)


def _now_aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _persist_video(db: Session, job: MediaJob, video: bytes) -> list:
    fd, raw_path = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    path = Path(raw_path)
    digest = hashlib.sha256(video).hexdigest()
    try:
        path.write_bytes(video)
        token = sensitivity.set_run_level(job.sensitivity)
        try:
            return ArtifactStore(db).persist(
                invocation_id=job.invocation_id or job.id,
                run_id=job.run_id or "",
                tool_name="media.generate_video",
                artifacts=[
                    CollectedArtifact(
                        relative_path=f"generated-video-{digest[:12]}.mp4",
                        source=path,
                        size=len(video),
                        sha256=digest,
                    )
                ],
            )
        finally:
            sensitivity.reset_run_level(token)
    finally:
        path.unlink(missing_ok=True)


def tick_media_jobs(db: Session | None = None) -> int:
    """Submit queued jobs and poll running ones. Returns number of state changes."""
    owns = db is None
    session = db or SessionLocal()
    changed = 0
    try:
        for job in session.scalars(
            select(MediaJob).where(MediaJob.kind == "video", MediaJob.status == STATUS_QUEUED).limit(20)
        ).all():
            if not video_provider.configured():
                _fail(job, "视频生成 provider 未配置")
                changed += 1
                continue
            try:
                job.provider_job_id = video_provider.submit_video(job.prompt, model=job.model or None)
                job.status = STATUS_RUNNING
                job.model = job.model or settings.media_video_model
            except Exception as exc:  # noqa: BLE001 - provider failures become job state
                _fail(job, getattr(exc, "message", str(exc)))
            changed += 1

        session.flush()
        for job in session.scalars(
            select(MediaJob).where(MediaJob.kind == "video", MediaJob.status == STATUS_RUNNING).limit(50)
        ).all():
            changed += 1
            if not job.provider_job_id:
                _fail(job, "缺少 provider 任务 id")
                continue
            age = datetime.now(UTC) - _now_aware(job.created_at)
            if age.total_seconds() > settings.media_video_max_wait_seconds:
                _fail(job, "视频生成超时")
                continue
            try:
                result = video_provider.poll_video(job.provider_job_id)
            except Exception as exc:  # noqa: BLE001 - polling failure keeps running unless terminal
                logger.warning("video job poll failed", extra={"fields": {"job_id": job.id}})
                job.error = getattr(exc, "message", str(exc))[:2000]
                continue
            status = result["status"]
            if status == "succeeded":
                video = result["video"]
                rows = _persist_video(session, job, video)
                if not rows:
                    _fail(job, "生成的视频未能登记为产物")
                    continue
                row = rows[0]
                job.status = STATUS_SUCCEEDED
                job.artifact_id = row.id
                job.error = ""
                job.result = {
                    "artifact_id": row.id,
                    "path": row.path,
                    "sha256": row.sha256,
                    "size": row.size_bytes,
                }
                duration = result.get("duration_seconds")
                if duration is not None:
                    job.result["duration_seconds"] = duration
                    settle_video_task_budget(session, job.conversation_id, float(duration))
                job.finished_at = datetime.now(UTC)
            elif status == "failed":
                _fail(job, result.get("error") or "provider 报告视频生成失败")
            elif status == "queued":
                job.status = STATUS_QUEUED
        session.commit()
        return changed
    finally:
        if owns:
            session.close()


async def media_job_worker_loop() -> None:
    logger.info(
        "media job worker started",
        extra={"fields": {"tick_seconds": settings.media_video_poll_interval_seconds}},
    )
    while True:
        try:
            await asyncio.to_thread(tick_media_jobs)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("media job tick failed")
        await asyncio.sleep(max(1.0, settings.media_video_poll_interval_seconds))
