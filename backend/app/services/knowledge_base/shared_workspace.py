"""Atomic publication of small, trusted SQLite snapshots to a shared Redis primary."""

import argparse
import json
import sqlite3
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from redis import Redis
from redis.exceptions import WatchError

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

from .managed_index import ManagedIndex

MAX_BYTES = 32 * 1024 * 1024


@lru_cache(maxsize=2)
def _redis(url: str) -> Any:
    if not url:
        raise RuntimeError("Shared indexes require REDIS_URL")
    return Redis.from_url(url, decode_responses=False, socket_timeout=5, socket_connect_timeout=2)


def _key(tenant, base):
    return "agent-os:knowledge:v1:" + json.dumps([tenant, base])


def _swap(tenant, base, expected, values):
    key = _key(tenant, base)
    with _redis(settings.redis_url).pipeline() as pipe:
        try:
            pipe.watch(key)
            current = (pipe.hget(key, "revision") or b"new").decode()
            if current == expected:
                revision = uuid4().hex
                pipe.multi()
                pipe.hset(key, mapping={**values, "revision": revision})
                pipe.execute()
                return revision
        except WatchError:
            pass
    raise AppError(ErrorCode.CONFLICT, "Shared index changed. Reload before publishing.", status_code=409)


def snapshot_lineage(old, new):
    """Prevent a stale or divergent builder from restoring revoked readers."""
    for table, ordering in (("revisions", "rev"), ("generations", "generation")):
        sql = f"SELECT * FROM {table} ORDER BY {ordering}"
        rows = new.db.execute(sql)
        if any(row != next(rows, None) for row in old.db.execute(sql)):
            raise AppError(ErrorCode.CONFLICT, "Divergent workspace history", status_code=409)
    last = old.db.execute("SELECT coalesce(max(generation),0) FROM generations").fetchone()[0]
    sql = "SELECT generation,rev FROM members WHERE generation<=? ORDER BY generation,rev"
    if old.db.execute(sql, (last,)).fetchall() != new.db.execute(sql, (last,)).fetchall():
        raise AppError(ErrorCode.CONFLICT, "Divergent generation membership", status_code=409)


def publish(path: Path, tenant: str, base: str, expected: str):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Workspace exceeds 32 MiB")
    store = ManagedIndex(path, tenant, base, existing=True)
    try:
        store.db.execute("BEGIN")
        active = store.db.execute("SELECT active FROM scope").fetchone()[0]
        data = store.db.serialize()
        if len(data) > MAX_BYTES:
            raise ValueError("Workspace exceeds 32 MiB")
    finally:
        store.db.close()
    # A later publish must preserve the live selection, including a rollback on another replica.
    client = _redis(settings.redis_url)
    prior, previous = client.hmget(_key(tenant, base), ["active", "image"])
    if prior is not None:
        active = int(prior)
    with _snapshot(data, tenant, base, 0) as new:
        if previous:
            with _snapshot(previous, tenant, base, 0) as old:
                snapshot_lineage(old, new)
    return _swap(tenant, base, expected, {"image": data, "active": active or 0})


@contextmanager
def _snapshot(data, tenant, base, active):
    if not data or len(data) > MAX_BYTES:
        raise AppError(ErrorCode.NOT_FOUND, "No shared index", status_code=404)
    store = ManagedIndex.__new__(ManagedIndex)
    store.db = sqlite3.connect(":memory:")
    try:
        store.db.deserialize(data)
        store.db.execute("PRAGMA trusted_schema=OFF")
        if store.db.execute("SELECT tenant,base FROM scope").fetchall() != [(tenant, base)]:
            raise ValueError("Shared workspace scope mismatch")
        if active:
            store.activate(active)
        else:
            with store.db:
                store.db.execute("UPDATE scope SET active=NULL")
        yield store
    finally:
        store.db.close()


@contextmanager
def shared_workspace(tenant, base):
    revision, active, image = _redis(settings.redis_url).hmget(_key(tenant, base), ["revision", "active", "image"])
    before = int(active or 0)
    with _snapshot(image, tenant, base, before) as store:
        yield store
        after = store.db.execute("SELECT active FROM scope").fetchone()[0] or 0
        if after != before:
            _swap(tenant, base, revision.decode(), {"active": after})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tenant")
    parser.add_argument("base")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--expected")
    args = parser.parse_args()
    if args.file:
        if not args.expected:
            parser.error("Provide --expected new for the first publish or the previous revision")
        print(publish(args.file, args.tenant, args.base, args.expected))
    else:
        rev, generation = _redis(settings.redis_url).hmget(_key(args.tenant, args.base), ["revision", "active"])
        print(json.dumps({"revision": (rev or b"new").decode(), "active": int(generation or 0)}))
