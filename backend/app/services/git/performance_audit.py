"""Bounded, read-only static checks on Git blobs. Never import or execute repository code."""

from __future__ import annotations

import ast
import io
import re
from collections import Counter
from pathlib import PurePosixPath
from threading import BoundedSemaphore
from typing import Any

from app.core.errors import AppError, ErrorCode
from app.services.git.repo import _run_git
from app.services.git.target import GitTarget

_SLOTS = BoundedSemaphore(2)
_MAX_FILES = 3500
_MAX_BYTES = 20 * 1024 * 1024
_MAX_FILE = 256 * 1024
_TREE_LIMIT = 4 * 1024 * 1024
_SKIP = {
    "node_modules",
    "dist",
    "build",
    "vendor",
    "coverage",
    "target",
    "venv",
    "__pycache__",
    "fixtures",
    "tests",
    "test",
}
_CONFIG = {
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    "dockerfile",
    "docker-compose.yml",
    "nginx.conf",
    "go.mod",
    "cargo.toml",
    "pom.xml",
}
_JS = {".ts", ".tsx", ".js", ".jsx", ".vue", ".mjs"}
_STACK = {
    "React": "react",
    "Vue": "vue",
    "Vite": "vite",
    "Next.js": "next",
    "FastAPI": "fastapi",
    "Django": "django",
    "Flask": "flask",
    "SQLAlchemy": "sqlalchemy",
    "Redis": "redis",
    "PostgreSQL": "postgres",
    "MySQL": "mysql",
    "SQLite": "sqlite",
    "Express": "express",
}
# A rule identifies a review site, never an observed latency or a missing index.
_RULES = {
    "query_loop": ("queries", "P1"),
    "deep_offset": ("indexes", "P2"),
    "blocking_async": ("concurrency", "P1"),
    "serial_await": ("concurrency", "P2"),
    "no_store": ("cache", "P3"),
    "inline_context": ("render", "P2"),
    "barrel_import": ("bundle", "P2"),
    "unbounded_all": ("payload", "P2"),
    "eager_editor": ("lazy", "P2"),
    "client_loop": ("resources", "P2"),
}
_JS_RULES = {
    "serial_await": re.compile(r"\bfor\s*\([^)]*\)\s*\{?\s*await\b"),
    "inline_context": re.compile(r"\.Provider\b[^>]{0,140}\bvalue\s*=\s*\{\s*\{"),
    "barrel_import": re.compile(
        r"""import\s+\*\s+as\s+\w+\s+from\s+['"](?:lodash|antd|lucide-react|@mui/material)['"]"""
    ),
    "eager_editor": re.compile(
        r"""^\s*import\s+(?!type\b).*?from\s+['"](?:monaco-editor|@monaco-editor/react|mermaid|echarts|elkjs)['"]""",
        re.M,
    ),
}
_NO_STORE = re.compile(r"""(?:cache-control|cache)['"]?\s*:\s*['"]?no-store""", re.I)


def _invalid() -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR, "无法读取性能分析所需的提交，请确认仓库已有提交且版本有效。", status_code=422
    )


class _PythonChecks(ast.NodeVisitor):
    def __init__(self) -> None:
        self.hits: list[tuple[str, int]] = []
        self.in_loop = False
        self.in_async = False

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        old = self.in_loop, self.in_async
        self.in_loop, self.in_async = False, isinstance(node, ast.AsyncFunctionDef)
        self.generic_visit(node)
        self.in_loop, self.in_async = old

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_For(self, node: ast.For | ast.AsyncFor | ast.While) -> None:
        self.visit(node.test if isinstance(node, ast.While) else node.iter)
        previous = self.in_loop
        self.in_loop = True
        for child in node.body:
            self.visit(child)
        self.in_loop = previous
        for child in node.orelse:
            self.visit(child)

    visit_AsyncFor = visit_For
    visit_While = visit_For

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute):
            method = node.func.attr
            obj = node.func.value
            owner = obj.id if isinstance(obj, ast.Name) else ""
            if (
                self.in_loop
                and owner in {"db", "session", "cursor"}
                and method in {"get", "execute", "scalar", "scalars", "query"}
            ):
                self.hits.append(("query_loop", node.lineno))
            if self.in_loop and owner == "httpx" and method in {"Client", "AsyncClient"}:
                self.hits.append(("client_loop", node.lineno))
            if self.in_async and (
                (owner == "time" and method == "sleep")
                or (owner == "requests" and method in {"get", "post", "request", "put", "delete"})
            ):
                self.hits.append(("blocking_async", node.lineno))
            if (
                method == "offset"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, int)
                and node.args[0].value >= 1000
            ):
                self.hits.append(("deep_offset", node.lineno))
            if (
                method == "all"
                and isinstance(obj, ast.Call)
                and isinstance(obj.func, ast.Attribute)
                and obj.func.attr in {"query", "scalars"}
            ) and not any(isinstance(n, ast.Attribute) and n.attr in {"limit", "fetch"} for n in ast.walk(obj)):
                self.hits.append(("unbounded_all", node.lineno))
        self.generic_visit(node)


def _checks(path: PurePosixPath, text: str) -> list[tuple[str, int]]:
    hits = []
    if path.suffix == ".py":
        visitor = _PythonChecks()
        visitor.visit(ast.parse(text))
        hits.extend(visitor.hits)
    if path.suffix in _JS:
        for rule, pattern in _JS_RULES.items():
            match = pattern.search(text)
            if match:
                hits.append((rule, text.count("\n", 0, match.start()) + 1))
    match = _NO_STORE.search(text)
    if match:
        hits.append(("no_store", text.count("\n", 0, match.start()) + 1))
    return hits


def _scan(target: GitTarget, revision: str) -> dict[str, Any]:
    if not re.fullmatch(r"HEAD|[0-9a-fA-F]{7,64}", revision):
        raise _invalid()
    code, raw, _ = _run_git(
        target,
        ["rev-parse", "--verify", revision + "^{commit}"],
        timeout=5,
        max_bytes=128,
        read_query=True,
        check=False,
    )
    commit = raw.strip().decode("ascii", "replace")
    if code or not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise _invalid()
    _, tree, _ = _run_git(
        target, ["ls-tree", "-rlz", commit], timeout=20, max_bytes=_TREE_LIMIT + 1, read_query=True
    )
    selected: list[tuple[PurePosixPath, bytes, int]] = []
    size = skipped = 0
    stack: set[str] = set()
    for entry in tree[:_TREE_LIMIT].split(b"\0")[:-1]:
        meta, _, name = entry.partition(b"\t")
        mode, kind, oid, length = meta.split()
        path = PurePosixPath(name.decode("utf8", "replace"))
        base = path.name.lower()
        if (
            kind != b"blob"
            or mode not in {b"100644", b"100755"}
            or any(part.startswith(".") or part.lower() in _SKIP for part in path.parts)
        ):
            continue
        if base not in _CONFIG and path.suffix not in _JS | {".py", ".conf"}:
            continue
        if any(word in base for word in ("secret", "credential", ".test.", ".spec.", ".min.", ".d.ts")):
            continue
        n = int(length)
        if n > _MAX_FILE or size + n > _MAX_BYTES or len(selected) >= _MAX_FILES:
            skipped += 1
            continue
        size += n
        selected.append((path, oid, n))
    _, data, _ = _run_git(
        target,
        ["cat-file", "--batch"],
        timeout=25,
        max_bytes=size + 128 * len(selected),
        read_query=True,
        stdin=b"".join(oid + b"\n" for _, oid, _ in selected),
    )
    stream = io.BytesIO(data)
    counts: Counter[str] = Counter()
    findings = []
    scanned = 0
    for path, oid, n in selected:
        if stream.readline().split() != [oid, b"blob", str(n).encode()]:
            raise _invalid()
        blob = stream.read(n)
        if stream.read(1) != b"\n":
            raise _invalid()
        if b"\0" in blob:
            skipped += 1
            continue
        try:
            text = blob.decode("utf-8-sig")
            hits = _checks(path, text)
        except (ValueError, SyntaxError, RecursionError, OverflowError):
            skipped += 1
            continue
        scanned += 1
        if path.name.lower() in _CONFIG:
            lower = text.lower()
            stack.update(
                label for label, word in _STACK.items() if re.search(rf"(?<![\w-]){word}(?![\w-])", lower)
            )
            stack.update(
                {
                    "dockerfile": ["Docker"],
                    "docker-compose.yml": ["Docker Compose"],
                    "package.json": ["Node.js"],
                    "go.mod": ["Go"],
                    "cargo.toml": ["Rust"],
                    "pom.xml": ["Maven"],
                    "nginx.conf": ["Nginx"],
                }.get(path.name.lower(), [])
            )
        if path.suffix in {".py", ".ts", ".tsx", ".js", ".jsx", ".vue"}:
            stack.add(
                {".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".vue": "Vue"}.get(
                    path.suffix, "JavaScript"
                )
            )
        for rule, line in hits:
            category, priority = _RULES[rule]
            counts[category] += 1
            if counts[category] <= 20:
                findings.append(
                    {"rule": rule, "category": category, "priority": priority, "path": str(path), "line": line}
                )
    return {
        "revision": commit,
        "stack": sorted(stack),
        "scanned": scanned,
        "skipped": skipped,
        "tree_truncated": len(tree) > _TREE_LIMIT,
        "counts": dict(counts),
        "findings": sorted(findings, key=lambda item: item["priority"]),
        "evidence": "static",
    }


def audit_repository(target: GitTarget, revision: str) -> dict[str, Any]:
    if not _SLOTS.acquire(blocking=False):
        raise AppError(ErrorCode.INTERNAL_ERROR, "性能分析任务繁忙，请稍后重试。", status_code=503)
    try:
        return _scan(target, revision)
    finally:
        _SLOTS.release()
