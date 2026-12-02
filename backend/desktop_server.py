"""Entry point for the packaged desktop sidecar.

Tauri starts this process in release builds. Unlike `uvicorn --reload`, it is a
single frozen process: no reloader, no source files next to the executable.
All mutable data is pointed at the desktop app data directory by the Rust host.
"""

from __future__ import annotations

import multiprocessing
import os
import sys

import uvicorn

from app.main import app


def main() -> None:
    multiprocessing.freeze_support()

    host = os.environ.get("OAOS_DESKTOP_HOST", "127.0.0.1")
    port = int(os.environ.get("OAOS_DESKTOP_PORT", "18765"))

    # Relative defaults (.env, SQLite, artifacts, model catalog) resolve inside
    # the writable app-data directory chosen by Tauri.
    data_dir = os.environ.get("OAOS_DESKTOP_DATA_DIR")
    if data_dir:
        os.makedirs(data_dir, exist_ok=True)
        os.chdir(data_dir)

    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
        access_log=False,
    )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
