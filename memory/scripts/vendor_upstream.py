"""Vendor octop-memory into this package, applying the documented mechanical renames.

Usage:
    python scripts/vendor_upstream.py --source <unpacked upstream tree> --target <output dir>

The copy is byte-identical apart from the rename table in ``RENAMES``; local-only files
(``NOTICE``, ``UPSTREAM.md``, this script) are never overwritten because they are not in
``COPY_PATHS``.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

COPY_PATHS = [
    "src/octop_memory",
    "tests",
    "docs",
    "scripts",
    "evals",
    "examples",
    "plugins",
    ".github",
    "pyproject.toml",
    "README.md",
    "README_CN.md",
    "LICENSE",
    "CHANGELOG.md",
    "CHANGELOG_CN.md",
    "AGENTS.md",
    "ACKNOWLEDGMENTS.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "Makefile",
]

RENAMES = [
    ("octop_memory", "prism_memory"),
    ("octop-memory", "prism-memory"),
    ("octopmemory", "prismmemory"),
    ("Octop Memory", "Prism Memory"),
]

TEXT_SUFFIXES = {".py", ".md", ".toml", ".html", ".typed", ".txt", ".json", ".yml", ".yaml", ".sh"}


def _copy(source: Path, target: Path) -> None:
    for relative in COPY_PATHS:
        src = source / relative
        if not src.exists():
            continue
        dst = target / relative
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


def _rename_dirs(root: Path) -> int:
    renamed = 0
    for path in sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        if path.is_dir() and path.name in {"octopmemory", "octop_memory"}:
            path.rename(path.with_name(path.name.replace("octopmemory", "prismmemory").replace("octop_memory", "prism_memory")))
            renamed += 1
    return renamed


def _rewrite_text(root: Path) -> int:
    changed = 0
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8")
        new = text
        for old, replacement in RENAMES:
            new = new.replace(old, replacement)
        if new != text:
            path.write_text(new, encoding="utf-8", newline="")
            changed += 1
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    args = parser.parse_args()

    source: Path = args.source.resolve()
    target: Path = args.target.resolve()
    if not (source / "pyproject.toml").is_file():
        raise SystemExit(f"not an octop-memory checkout: {source}")

    target.mkdir(parents=True, exist_ok=True)
    _copy(source, target)
    dirs = _rename_dirs(target)
    files = _rewrite_text(target)
    print(f"vendored into {target}: {dirs} directories and {files} files renamed")


if __name__ == "__main__":
    main()
