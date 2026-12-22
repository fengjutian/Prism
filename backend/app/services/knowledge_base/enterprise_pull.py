"""Operator-only ingestion from an HTTPS JSON feed or a read-only SQL view."""

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import create_engine, text

from .embeddings import get_embedding_provider
from .managed_index import ManagedIndex


class SourceRow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1, max_length=160, pattern=r"^[\w.-]+$")
    content: str | None = Field(max_length=1_000_000)
    readers: list[str] | None


def read_feed(url: str, token: str):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Expected an HTTPS source")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.stream("GET", url, headers=headers, timeout=20, follow_redirects=False) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > 10_000_000:
                raise ValueError("Feed too large")
            body.extend(chunk)
        return json.loads(body)


def read_view(url: str):
    engine = create_engine(url)
    try:
        with engine.connect() as db:
            result = db.execution_options(stream_results=True).execute(
                text("SELECT id, content, readers FROM knowledge_export")
            )
            rows: list[dict] = []
            for row in result.mappings():
                if len(rows) >= 10000:
                    raise ValueError("Split large exports into smaller views")
                acl = row["readers"]
                rows.append(
                    {
                        "id": row["id"],
                        "content": row["content"],
                        "readers": json.loads(acl) if isinstance(acl, str) else acl,
                    }
                )
            return rows
    finally:
        engine.dispose()


def import_rows(store: ManagedIndex, source: str, records):
    rows: list[SourceRow] = TypeAdapter(list[SourceRow]).validate_python(records)
    if not source.isidentifier() or len({r.id for r in rows}) != len(rows):
        raise ValueError("Invalid namespace or duplicate document")
    with store.db:
        store.db.execute("BEGIN IMMEDIATE")
        for row in rows:
            if row.readers and any(not value.startswith(("role:", "user:", "key:")) for value in row.readers):
                raise ValueError("Invalid ACL")
            doc = f"{source}:{row.id}"
            existing = store.db.execute("SELECT source FROM current_docs WHERE doc=?", (doc,)).fetchone()
            if existing and existing[0] != source:
                raise ValueError("Document belongs to a different source")
            store._append(doc, row.content, source, json.dumps(row.readers))
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("tenant")
    parser.add_argument("base")
    parser.add_argument("source")
    parser.add_argument("kind", choices=["sql", "https", "sharepoint", "confluence", "feishu"])
    args = parser.parse_args()
    if args.kind in {"sql", "https"}:
        url = os.environ["KNOWLEDGE_SOURCE_URL"]
        records = read_view(url) if args.kind == "sql" else read_feed(url, os.getenv("KNOWLEDGE_SOURCE_TOKEN", ""))
    else:
        from .page_connectors import page_records

        records = page_records(args.kind, read_feed)
    store = ManagedIndex(args.file, args.tenant, args.base)
    try:
        count = import_rows(store, args.source, records)
        print(json.dumps({"rows": count, "generation": store.build(get_embedding_provider())}))
    finally:
        store.db.close()
