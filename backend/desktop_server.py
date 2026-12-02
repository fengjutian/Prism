"""Entry point for the packaged desktop sidecar.

Tauri starts this process in release builds. Unlike `uvicorn --reload`, it is a
single frozen process: no reloader, no source files next to the executable.
All mutable data is pointed at the desktop app data directory by the Rust host.

Environment must be prepared *before* importing `app.main`: the SQLAlchemy
engine is created at import time, so a later chdir would leave it pointing at
the wrong (usually read-only) working directory.
"""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path


def prepare_data_dir() -> None:
    data_dir = os.environ.get("OAOS_DESKTOP_DATA_DIR")
    if not data_dir:
        return
    root = Path(data_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    (root / "artifacts").mkdir(exist_ok=True)
    (root / "hub" / "skills").mkdir(parents=True, exist_ok=True)
    (root / "model-catalog").mkdir(exist_ok=True)
    os.chdir(root)

    # Absolute paths avoid SQLite resolving a relative URL after the chdir.
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(root / 'agent_platform.db').as_posix()}")
    os.environ.setdefault("ARTIFACT_DIR", str(root / "artifacts"))
    os.environ.setdefault("LOCAL_MODEL_CATALOG_PATH", str(root / "model-catalog" / "catalog.sqlite3"))
    os.environ.setdefault("SKILL_HUB_DIR", str(root / "hub" / "skills"))


def main() -> None:
    multiprocessing.freeze_support()
    prepare_data_dir()

    import uvicorn

    from app.main import app

    host = os.environ.get("OAOS_DESKTOP_HOST", "127.0.0.1")
    port = int(os.environ.get("OAOS_DESKTOP_PORT", "18765"))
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
