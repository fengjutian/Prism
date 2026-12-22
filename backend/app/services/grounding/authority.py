"""Read-time evidence checks. Store references and digests only."""

import hashlib
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.config import settings
from app.core.request_context import principal_var
from app.core.tenancy import current_tenant
from app.models.entities import KnowledgeBase, KnowledgeChunk, KnowledgeDocument
from app.models.grounding_records import SourceLink


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def authority_check(base, document, sha, now=None):
    registry = settings.grounding_authority.get(current_tenant(), {})
    if base not in registry:
        return "unmanaged"
    instant = now or datetime.now(UTC)
    entries = [e for e in registry[base] if e.starts <= instant]
    matches = [e for e in entries if e.document == document and e.sha256 == sha]
    if len(matches) != 1:
        return None
    item = matches[0]
    peers = [e for e in entries if e.family == item.family and e.revision >= item.revision]
    if len(peers) != 1 or (item.ends and instant >= item.ends):
        return None
    return f"{item.family}@{item.revision}"


def reference(db, citation):
    base, doc = citation["base_id"], citation["document_id"]
    if doc.startswith("managed:"):
        # Managed sidecars have no authoritative document body in the platform DB.
        return None
    row = db.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == doc, KnowledgeDocument.knowledge_base_id == base)
        .execution_options(populate_existing=True)
    )
    if not row or row.index_status != "ready":
        return None
    sha = digest(row.content)
    version = authority_check(base, doc, sha)
    if not version:
        return None
    ref = {"base_id": base, "document_id": doc, "sha256": sha, "version": version}
    if citation.get("chunk_id") and not citation.get("label", "").startswith("F"):
        text = db.scalar(
            select(KnowledgeChunk.text).where(
                KnowledgeChunk.id == citation["chunk_id"],
                KnowledgeChunk.document_id == doc,
                KnowledgeChunk.knowledge_base_id == base,
            )
        )
        if not text or (version != "unmanaged" and text not in row.content):
            return None
        ref.update(chunk_id=citation["chunk_id"], chunk_sha256=digest(text))
    return ref


def bind_sources(db, state):
    for citation in state.run.knowledge_citations or []:
        label = citation["label"]
        if label not in state.review_evidence:
            continue
        ref = reference(db, citation)
        if ref:
            state.source_links[label] = ref
        elif citation["base_id"] in settings.grounding_authority.get(current_tenant(), {}) or not citation[
            "document_id"
        ].startswith("managed:"):
            state.review_evidence.pop(label, None)


def current_sources(db, refs, agent_id):
    from app.services.governance import abac
    from app.services.knowledge_base.knowledge import agent_allowed

    principal = principal_var.get()
    for ref in refs:
        if reference(db, ref) != ref:
            return False
        base = db.get(KnowledgeBase, ref["base_id"])
        if not base or not agent_allowed(base, agent_id) or principal is None:
            return False
        if not abac.decide(db, principal, action="read", resource_type="knowledge_base", resource=base).allowed:
            return False
    return True


def blocked_sessions(db, agent_id, sessions):
    # The memory library exposes source sessions, not individual turn IDs.
    invalid = set()
    if not sessions:
        return invalid
    for link in db.scalars(select(SourceLink).where(SourceLink.conversation_id.in_(sessions))):
        if link.conversation_id not in invalid and not current_sources(db, link.sources, agent_id):
            invalid.add(link.conversation_id)
    return invalid
