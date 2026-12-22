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
import threading
from functools import partial
from importlib import import_module
from pathlib import Path

_load_uvicorn = partial(import_module, "uvicorn")
_load_main = partial(import_module, "app.main")
_load_pymupdf = partial(import_module, "pymupdf")
_load_ocr = partial(import_module, "app.services.knowledge_base.ocr")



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
    if sys.argv[1:] == ["--check-ocr"]:
        pymupdf = _load_pymupdf()

        LocalOcrProvider = _load_ocr().LocalOcrProvider

        with pymupdf.open() as document:
            document.new_page().insert_text((72, 110), "PRISM DESKTOP", fontsize=30)
            pages = LocalOcrProvider().ocr("smoke.pdf", document.tobytes())
        if "PRISM DESKTOP" not in pages.get(0, "").upper():
            raise SystemExit("Packaged OCR did not recognize the smoke-test text")
        return
    prepare_data_dir()

    uvicorn = _load_uvicorn()

    app = _load_main().app

    host = os.environ.get("OAOS_DESKTOP_HOST", "127.0.0.1")
    port = int(os.environ.get("OAOS_DESKTOP_PORT", "18765"))
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level=os.environ.get("LOG_LEVEL", "info").lower(),
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )
    if os.environ.get("OAOS_DESKTOP_MANAGED") == "1":
        # EOF also covers abrupt exit of the Tauri host. Let the frozen
        # application exit normally so the onefile loader can clean up.
        def watch_host() -> None:
            os.read(sys.stdin.fileno(), 1)
            server.should_exit = True

        threading.Thread(target=watch_host, daemon=True).start()
    server.run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
