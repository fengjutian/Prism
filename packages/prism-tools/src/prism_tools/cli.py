import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import diagnostics
from .registry import ToolRegistry
from .transport import encode


def main():
    parser = argparse.ArgumentParser(description="Browse the Prism tool catalog")
    parser.add_argument("query", nargs="?")
    parser.add_argument("--kit")
    parser.add_argument("--limit", type=int, default=10)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--describe")
    modes.add_argument("--run", metavar="TOOL")
    modes.add_argument("--doctor", action="store_true")
    modes.add_argument("--install", choices=diagnostics.GROUPS)
    parser.add_argument("--args", default="{}", help="Arguments as JSON, or - for stdin")
    parser.add_argument("--input", action="append", default=[], metavar="NAME=FILE")
    parser.add_argument("--repository", type=Path, help="Trusted Git checkout, selected by the operator")
    args = parser.parse_args()
    registry = ToolRegistry.from_env(repository=args.repository)
    if args.limit < 0:
        parser.error("limit must be non-negative")
    if args.install:
        diagnostics.install(args.install)
        return
    if args.doctor:
        result = diagnostics.health(registry)
    elif args.run:
        files = {}
        for pair in args.input:
            key, sep, path = pair.partition("=")
            if not key or not sep or key in files or not Path(path).is_file():
                parser.error("Expected unique NAME=FILE entries")
            files[key] = Path(path)

        def read_bytes(key):
            with files[key].open("rb") as stream:
                return stream.read(32 * 1024**2 + 1)

        try:
            params = json.load(sys.stdin) if args.args == "-" else json.loads(args.args)
            result = encode(registry.execute(args.run, params, read_bytes=read_bytes))
        except (ValueError, KeyError, OSError, ImportError, NotImplementedError) as exc:
            parser.error(str(exc))
    elif args.describe:
        try:
            result = asdict(registry.describe(args.describe))
        except KeyError:
            parser.error("unknown tool")
    else:
        rows = (
            registry.search(args.query, limit=args.limit, kit=args.kit)
            if args.query
            else registry.list(kit=args.kit)[: args.limit]
        )
        result = [asdict(item) for item in rows]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
