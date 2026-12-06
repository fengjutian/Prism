"""边界检查：库本身不能依赖宿主，只有显式的 `server/` 可以依赖 Web 框架。

这条测试是「独立包」这个承诺的执行者。没有它，半年后一定有人在这里
`from app.core.config import settings`，然后包就再也装不进别的进程了。

L2 的 `server/` 是例外：它本来就是一个 FastAPI 应用（`[server]` extra），
允许 fastapi / starlette / uvicorn；但仍禁止 SQLAlchemy 与宿主代码。
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "prism_gateway"
SERVER = SRC / "server"
CORE_FORBIDDEN_ROOTS = {"fastapi", "starlette", "sqlalchemy", "alembic", "app", "uvicorn"}
SERVER_FORBIDDEN_ROOTS = {"sqlalchemy", "alembic", "app"}
FORBIDDEN_CALLS = {"os.environ", "os.getenv", "dotenv"}


def _python_files(root: Path = SRC) -> list[Path]:
    return sorted(root.rglob("*.py"))


def _core_files() -> list[Path]:
    return [path for path in _python_files() if SERVER not in path.parents]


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


def test_core_does_not_import_host_frameworks():
    offenders: dict[str, set[str]] = {}
    for path in _core_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bad = _imported_roots(tree) & CORE_FORBIDDEN_ROOTS
        if bad:
            offenders[str(path.relative_to(SRC))] = bad
    assert offenders == {}


def test_server_only_depends_on_web_framework():
    offenders: dict[str, set[str]] = {}
    for path in _python_files(SERVER):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bad = _imported_roots(tree) & SERVER_FORBIDDEN_ROOTS
        if bad:
            offenders[str(path.relative_to(SRC))] = bad
    assert offenders == {}


def test_library_does_not_read_environment():
    """只有显式启动的 `server/cli.py` 读环境变量。"""
    offenders: list[str] = []
    for path in _core_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute | ast.Name) and _dedotted(node) in FORBIDDEN_CALLS:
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
