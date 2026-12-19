#!/usr/bin/env python3
"""Render a Graphviz DOT diagram to PNG/SVG inside the Office image.

Usage:
    python3 render_diagram.py --check
    python3 render_diagram.py input.dot /workspace/output/diagram.png
    cat diagram.dot | python3 render_diagram.py - /workspace/output/diagram.png

Exit codes: 0 ok; 1 missing graphviz / dot failure; 2 invalid input.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

FORMATS = {".png": "png", ".svg": "svg"}


def check() -> int:
    dot = shutil.which("dot")
    if not dot:
        print("graphviz not installed: build the image with --build-arg CHARTS=on", file=sys.stderr)
        return 1
    print(f"graphviz: {dot}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", help="DOT file, or - for stdin")
    parser.add_argument("output", nargs="?", help="output .png or .svg")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    if args.check:
        return check()

    if not args.source or not args.output:
        print("usage: render_diagram.py SOURCE OUTPUT", file=sys.stderr)
        return 2
    output = Path(args.output)
    fmt = FORMATS.get(output.suffix.lower())
    if fmt is None:
        print("output must end with .png or .svg", file=sys.stderr)
        return 2
    dot = shutil.which("dot")
    if not dot:
        print("graphviz not installed: build the image with --build-arg CHARTS=on", file=sys.stderr)
        return 1

    if args.source == "-":
        source = sys.stdin.buffer.read()
    else:
        try:
            source = Path(args.source).read_bytes()
        except OSError as exc:
            print(f"cannot read source: {exc}", file=sys.stderr)
            return 2
    if not source.strip():
        print("DOT source is empty", file=sys.stderr)
        return 2

    output.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [dot, f"-T{fmt}", "-o", str(output)],
        input=source,
        capture_output=True,
    )
    if result.returncode != 0:
        print(result.stderr.decode("utf-8", errors="replace").strip(), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
