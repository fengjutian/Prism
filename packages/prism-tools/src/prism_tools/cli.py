import argparse
import json
from dataclasses import asdict

from .registry import ToolRegistry


def main():
    parser = argparse.ArgumentParser(description="Browse the Prism tool catalog")
    parser.add_argument("query", nargs="?")
    parser.add_argument("--kit")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--describe")
    args = parser.parse_args()
    registry = ToolRegistry()
    if args.limit < 0:
        parser.error("limit must be non-negative")
    if args.describe:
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
