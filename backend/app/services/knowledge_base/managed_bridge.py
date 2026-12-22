"""Supplement already authorized knowledge bases with operator-bound snapshots."""

import logging
from contextlib import contextmanager
from dataclasses import replace
from itertools import zip_longest
from pathlib import Path

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.security import READ, Principal
from app.core.tenancy import current_tenant

from .embeddings import get_embedding_provider
from .knowledge import RetrievalHit
from .managed_index import ManagedIndex

logger = logging.getLogger(__name__)


@contextmanager
def workspace(base_id: str, principal: Principal):
    tenant = current_tenant()
    path = settings.knowledge_workspaces.get(tenant, {}).get(base_id)
    if (
        not path
        or principal.is_anonymous
        or not principal.can(READ)
        or principal.tenant_id != tenant
        or (path != "redis" and not Path(path).is_file())
    ):
        raise AppError(ErrorCode.NOT_FOUND, "No bound index", status_code=404)
    if path == "redis":
        from .shared_workspace import shared_workspace

        with shared_workspace(tenant, base_id) as shared:
            yield shared
        return
    store = ManagedIndex(Path(path), tenant, base_id, existing=True)
    try:
        yield store
    finally:
        store.db.close()


def managed_hits(base_id: str, principal: Principal | None, query: str, limit: int):
    if (
        not principal
        or not query.strip()
        or not settings.knowledge_workspaces.get(current_tenant(), {}).get(base_id)
    ):
        return []
    try:
        with workspace(base_id, principal) as store:
            if not store.db.execute("SELECT active FROM scope").fetchone()[0]:
                return []
            identities = {f"key:{principal.key_id}", f"role:{principal.role}"}
            if principal.user_id:
                identities.add(f"user:{principal.user_id}")
            rows = store.search(
                query, get_embedding_provider(), principals=identities, base_readers=identities, limit=limit
            )
            return [
                RetrievalHit(
                    knowledge_base_id=base_id,
                    document_id=f"managed:{r['revision']}",
                    chunk_id=f"managed:{r['generation']}:{r['revision']}:{r['seq']}",
                    document_name=f"{r['doc']} (v{r['revision']} / #{r['generation']})",
                    seq=r["seq"],
                    text=r["text"],
                    score=r["score"],
                    section=r["section"],
                )
                for r in rows
            ]
    except Exception:
        logger.warning("Managed knowledge retrieval unavailable for base %s", base_id, exc_info=True)
        return []


def interleave_hits(primary, supplement, limit):
    if not supplement:
        return primary
    merged = [h for pair in zip_longest(supplement, primary) for h in pair if h is not None]
    return [replace(h, citation=f"[{i}]") for i, h in enumerate(merged[:limit], 1)]
