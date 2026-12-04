"""Prism-side boundary checks for the vendored library.

Upstream already proves its internal layering (`tests/test_architecture_boundaries.py`).
These two checks are the contract Prism adds on top: the package must stay a library,
not become part of the host application.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "prism_memory"
HOST_ROOTS = ("app", "backend", "gateway", "prisma", "frontend")


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_package_never_imports_host_application_modules() -> None:
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        for root in _imported_roots(path) & set(HOST_ROOTS):
            offenders.append(f"{path.relative_to(SRC)}: {root}")
    assert not offenders, "host imports leaked into the library: " + ", ".join(sorted(offenders))


def test_importing_the_library_pulls_no_web_or_orm_stack() -> None:
    code = (
        "import sys, prism_memory;"
        "heavy = [name for name in ('fastapi', 'sqlalchemy', 'starlette', 'uvicorn') if name in sys.modules];"
        "print(','.join(heavy))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "", f"core import pulled in: {result.stdout.strip()}"
