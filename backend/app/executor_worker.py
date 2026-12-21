"""Standalone persistent executor worker: ``python -m app.executor_worker``."""

from __future__ import annotations

import asyncio
import contextlib

from app.core.config import settings
from app.core.logging import configure_logging
from app.db.migrate import run_migrations
from app.services.execution.executor_jobs import executor_job_worker_loop


async def serve() -> None:
    if not settings.executor_job_worker_enabled:
        raise RuntimeError("EXECUTOR_JOB_WORKER_ENABLED=false，拒绝启动空转 worker")
    await executor_job_worker_loop()


def main() -> None:
    configure_logging(settings.log_level)
    if not settings.skip_migrations:
        run_migrations()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(serve())


if __name__ == "__main__":
    main()
