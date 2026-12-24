"""Closed command sets for user-approved Python and Rust project checks."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_bytes

PYTHON = {
    "shell.python.test": "-m unittest discover",
    "shell.python.pytest": "-m pytest -q",
    "shell.python.build": "-m pip wheel --no-deps --no-index --no-build-isolation --wheel-dir dist .",
    "shell.python.lint": "-m ruff check .",
    "shell.python.typecheck": "-m mypy .",
}
RUST = {
    "shell.rust.check": "cargo check --offline",
    "shell.rust.build": "cargo build --offline",
    "shell.rust.test": "cargo test --offline",
    "shell.rust.clippy": "cargo clippy --offline",
    "shell.rust.fmt_check": "cargo fmt --all -- --check",
}
TOOLS = {
    "shell.python.test": "本机审批后运行 Python unittest 自动发现测试。",
    "shell.python.pytest": "本机审批后运行 Python pytest 测试，需要预装 pytest。",
    "shell.python.build": "本机审批后离线构建 Python wheel 到 dist，需预装构建依赖。",
    "shell.python.lint": "本机审批后运行 Python Ruff 代码检查，不自动修复。",
    "shell.python.typecheck": "本机审批后运行 Python mypy 类型检查。",
    "shell.rust.check": "本机审批后运行 Rust cargo check 离线编译检查。",
    "shell.rust.build": "本机审批后执行 Rust Cargo 离线构建。",
    "shell.rust.test": "本机审批后执行 Rust Cargo 离线测试。",
    "shell.rust.clippy": "本机审批后执行 Rust Clippy 离线静态检查。",
    "shell.rust.fmt_check": "本机审批后检查 Rust 工作区格式，不修改源码。",
}
PYTHON_FILES = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")


def _python(root: Path) -> str:
    if os.name == "nt":
        return r".venv\Scripts\python.exe" if (root / ".venv/Scripts/python.exe").is_file() else "python"
    return ".venv/bin/python" if (root / ".venv/bin/python").is_file() else "python3"


def plan(name: str, root: Path, grant: str) -> dict:
    markers = PYTHON_FILES if name in PYTHON else ("Cargo.toml",)
    files = (*markers, "Cargo.lock") if name in RUST else markers
    digests = {}
    for file in files:
        if (root / file).is_file():
            data = read_local_bytes(file, grant_key=grant)
            digests[file] = hashlib.sha256(data).hexdigest()
    if not any(file in digests for file in markers):
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID, "授权根目录缺少对应的 Python 或 Rust 项目清单。", status_code=422
        )
    command = f"{_python(root)} {PYTHON[name]}" if name in PYTHON else RUST[name]
    return {"command": command, "manifests": digests}
