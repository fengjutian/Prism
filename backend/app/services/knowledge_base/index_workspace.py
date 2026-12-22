"""Local operator CLI. Accept a trusted operation as JSON on stdin."""

import argparse
import json
import sys
from pathlib import Path

from .embeddings import get_embedding_provider
from .managed_index import ManagedIndex


def index_workspace():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("tenant")
    parser.add_argument("base")
    args = parser.parse_args()
    op = json.load(sys.stdin)
    store = ManagedIndex(args.file, args.tenant, args.base)
    try:
        match op["action"]:
            case "put":
                print(store.put(op["doc"], op["content"], op["source"], op["readers"]))
            case "sync":
                print(store.sync_file(op["doc"], Path(op["path"]).resolve(strict=True)))
            case "build":
                print(store.build(get_embedding_provider()))
            case "activate":
                store.activate(int(op["generation"]))
            case "search":
                hits = store.search(
                    op["query"],
                    get_embedding_provider(),
                    principals=set(op["principals"]),
                    base_readers=set(op["base_readers"]),
                    rerank=op.get("rerank", False),
                )
                print(json.dumps(hits, ensure_ascii=False))
            case _:
                parser.error("Expected put, sync, build, activate or search")
    finally:
        store.db.close()


if __name__ == "__main__":
    index_workspace()
