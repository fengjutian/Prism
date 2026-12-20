"""Keep long-running background jobs marked alive while they are processed."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from sqlalchemy import update

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.base import now_utc


def _touch(model: Any, job_id: str) -> None:
    with SessionLocal() as db:
        db.execute(
            update(model)
            .where(model.id == job_id, model.status == "running")
            .values(heartbeat_at=now_utc())
        )
        db.commit()


@asynccontextmanager
async def job_heartbeat(
    model: Any,
    job_id: str,
    *,
    interval: float | None = None,
) -> AsyncIterator[None]:
    beat_interval = max(1.0, interval or settings.worker_heartbeat_seconds)
    stop = asyncio.Event()

    async def loop() -> None:
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=beat_interval)
                return
            except TimeoutError:
                await asyncio.to_thread(_touch, model, job_id)

    task = asyncio.create_task(loop(), name=f"job-heartbeat-{job_id}")
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
