#!/usr/bin/env python3
"""Build the PyInstaller backend sidecar consumed by the Tauri bundle.

Run with the backend virtualenv:

    backend/.venv/Scripts/python.exe scripts/build_sidecar.py

The executable is written to ``frontend/src-tauri/binaries`` with the Rust
target triple suffix Tauri expects for ``externalBin``.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

_load_PyInstaller = partial(import_module, "PyInstaller")

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FRONTEND = ROOT / "frontend"
BINARIES = FRONTEND / "src-tauri" / "binaries"
WORK = BACKEND / ".build" / "sidecar"
NAME = "agent-platform-backend"


def target_triple() -> str:
    output = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    for line in output.splitlines():
        if line.startswith("host: "):
            return line.removeprefix("host: ").strip()
    raise SystemExit("could not determine the Rust host target triple")


def add_data_arg(source: Path, dest: str) -> str:
    return f"{source}{os.pathsep}{dest}"


def main() -> int:
    try:
        _load_PyInstaller()
    except ImportError:
        print(
            "PyInstaller is not installed. Run:\n"
            "  cd backend && .venv/Scripts/python.exe -m pip install -r requirements/desktop.txt",
            file=sys.stderr,
        )
        return 2

    triple = target_triple()
    for package in ("rapidocr", "onnxruntime", "pymupdf"):
        if importlib.util.find_spec(package) is None:
            raise SystemExit(f"Missing desktop dependency: {package}. Install requirements/desktop.txt first.")
    BINARIES.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    dist = WORK / "dist"
    executor = ROOT / "rust-executor"
    subprocess.run(
        ["cargo", "build", "--locked", "--release", "--bin", "prism-shell", "--target-dir", str(WORK / "rust")],
        cwd=executor,
        check=True,
    )
    helper = WORK / "rust" / "release" / ("prism-shell.exe" if os.name == "nt" else "prism-shell")

    data: list[tuple[Path, str]] = [
        (BACKEND / "app" / "agent_templates", "app/agent_templates"),
        (BACKEND / "app" / "builtin_skills", "app/builtin_skills"),
        (BACKEND / "app" / "i18n", "app/i18n"),
        (BACKEND / "app" / "connector_catalog.json", "app"),
        (BACKEND / "alembic", "alembic"),
        (BACKEND / "alembic.ini", "."),
        (BACKEND / "hub", "hub"),
        (BACKEND / "plugins", "plugins"),
    ]
    market = BACKEND / "market"
    if market.is_dir():
        data.append((market, "market"))

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--add-binary",
        add_data_arg(helper, "."),
        "--name",
        NAME,
        "--distpath",
        str(dist),
        "--workpath",
        str(WORK / "build"),
        "--specpath",
        str(WORK),
        "--collect-submodules",
        "app",
        "--collect-all",
        "rapidocr",
        "--collect-all",
        "onnxruntime",
        "--collect-all",
        "pymupdf",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan.on",
    ]
    for source, dest in data:
        if source.exists():
            command.extend(["--add-data", add_data_arg(source, dest)])
    command.append(str(BACKEND / "desktop_server.py"))

    print("Building backend sidecar for", triple, flush=True)
    subprocess.run(command, cwd=BACKEND, check=True)

    suffix = ".exe" if os.name == "nt" else ""
    built = dist / f"{NAME}{suffix}"
    if not built.is_file():
        raise SystemExit(f"PyInstaller did not produce {built}")

    subprocess.run([str(built), "--check-ocr"], check=True, timeout=180)

    target = BINARIES / f"{NAME}-{triple}{suffix}"
    shutil.copy2(built, target)
    print(f"\nSidecar ready: {target} ({target.stat().st_size / 1024 / 1024:.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
