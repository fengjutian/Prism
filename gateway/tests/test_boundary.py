"""边界检查：包不能悄悄依赖宿主（FastAPI / SQLAlchemy / app.*）。

这条测试是「独立包」这个承诺的执行者。没有它，半年后一定有人在这里
`from app.core.config import settings`，然后包就再也装不进别的进程了。
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "prism_gateway"
FORBIDDEN_ROOTS = {"fastapi", "starlette", "sqlalchemy", "alembic", "app", "uvicorn"}
FORBIDDEN_CALLS = {"os.environ", "os.getenv", "dotenv"}


def _python_files() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def _imported_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def _dedotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def test_package_does_not_import_host_frameworks():
    offenders: dict[str, set[str]] = {}
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bad = _imported_roots(tree) & FORBIDDEN_ROOTS
        if bad:
            offenders[str(path.relative_to(SRC))] = bad
    assert offenders == {}


def test_package_does_not_read_environment():
    offenders: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute | ast.Name):
                if _dedotted(node) in FORBIDDEN_CALLS:
                    offenders.append(f"{path.relative_to(SRC)}:{node.lineno}")
    assert offenders == []


def test_package_does_not_reference_tenant_semantics():
    """租户是宿主概念，包只认不透明的 ChannelRef。"""
    offenders: list[str] = []
    for path in _python_files():
        source = path.read_text(encoding="utf-8")
        if "tenant_id" in source or "tenant:" in source:
            offenders.append(str(path.relative_to(SRC)))
    assert offenders == []
