"""Long-running job heartbeat updates."""

from __future__ import annotations

import asyncio

from app.db.session import SessionLocal
from app.models.entities import ModelDownloadJob
from app.services.operations.job_heartbeat import job_heartbeat


def test_job_heartbeat_touches_running_job():
    with SessionLocal() as db:
        job = ModelDownloadJob(kind="ollama", model_name="heartbeat-model", status="running")
        db.add(job)
        db.commit()
        job_id = job.id

    async def scenario() -> None:
        async with job_heartbeat(ModelDownloadJob, job_id, interval=1.0):
            await asyncio.sleep(1.2)

    asyncio.run(scenario())
    with SessionLocal() as db:
        row = db.get(ModelDownloadJob, job_id)
        assert row is not None
        assert row.heartbeat_at is not None
