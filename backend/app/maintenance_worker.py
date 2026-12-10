"""Run one maintenance process after the database has been initialized and migrated."""

import asyncio
import signal

from app.core.config import settings
from app.core.logging import configure_logging
from app.core.telemetry import init_telemetry
from app.runtime_lifecycle import background_tasks, shutdown_runtime


async def main() -> None:
    configure_logging(settings.log_level)
    init_telemetry()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_handler = signal.signal(signal.SIGTERM, lambda *_: loop.call_soon_threadsafe(stop.set))
    try:
        async with background_tasks(maintenance=True):
            await stop.wait()
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        await shutdown_runtime()


if __name__ == "__main__":
    asyncio.run(main())
