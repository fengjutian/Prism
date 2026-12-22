"""Read-time evidence checks. Store references and digests only."""

import hashlib
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.config import settings
from app.core.request_context import principal_var
from app.core.tenancy import current_tenant
from app.models.entities import KnowledgeBase, KnowledgeChunk, KnowledgeDocument, Run, RunEvent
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


def historical_sources(db, citations, event):
    """Reconstruct only the last accepted round, never trust today's text as yesterday's evidence."""
    rounds = event.get("rounds")
    if not isinstance(rounds, list) or not rounds or not isinstance(rounds[-1], list):
        return []
    refs = []
    for claim in rounds[-1]:
        if not isinstance(claim, dict) or claim.get("verdict") != "supported":
            return []
        label = claim.get("label")
        matches = [c for c in citations or [] if isinstance(c, dict) and c.get("label") == label]
        if not label or len(matches) != 1 or not all(matches[0].get(k) for k in ("base_id", "document_id")):
            return []
        ref = reference(db, matches[0])
        if not ref or ref.get("chunk_sha256", ref["sha256"]) != claim.get("sha256"):
            return []
        refs.append(ref)
    return refs


def blocked_sessions(db, agent_id, sessions):
    # The memory library exposes source sessions, not individual turn IDs.
    invalid = set()
    if not sessions:
        return invalid
    for link in db.scalars(select(SourceLink).where(SourceLink.conversation_id.in_(sessions))):
        if link.conversation_id not in invalid and not current_sources(db, link.sources, agent_id):
            invalid.add(link.conversation_id)
    history = (
        select(Run.conversation_id, Run.knowledge_citations, RunEvent.payload)
        .join(RunEvent, RunEvent.run_id == Run.id)
        .outerjoin(SourceLink, SourceLink.run_id == Run.id)
        .where(
            Run.conversation_id.in_(sessions),
            RunEvent.type == "knowledge.verification",
            SourceLink.run_id.is_(None),
        )
    )
    for session, citations, event in db.execute(history):
        if (
            session in invalid
            or not isinstance(event, dict)
            or event.get("outcome") not in {"verified", "corrected"}
        ):
            continue
        if not citations:
            continue
        refs = historical_sources(db, citations, event)
        if not refs or not current_sources(db, refs, agent_id):
            invalid.add(session)
    return invalid
