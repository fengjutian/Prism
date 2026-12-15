"""Delete artifact blobs and indexes together with their owning conversation."""

from __future__ import annotations

import logging
from collections.abc import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.entities import KnowledgeDocument, Run, ToolArtifact
from app.services.artifacts.service import artifact_storage_key
from app.services.knowledge_base.knowledge import delete_document
from app.services.storage.registry import get_storage_backend

logger = logging.getLogger(__name__)


def delete_conversation_artifacts(db: Session, conversation_ids: Iterable[str]) -> int:
    """Delete artifacts owned by conversations, including legacy rows linked through Run."""
    ids = tuple(dict.fromkeys(conversation_ids))
    if not ids:
        return 0

    legacy_run_ids = select(Run.id).where(Run.conversation_id.in_(ids))
    artifacts = list(
        db.scalars(
            select(ToolArtifact).where(
                or_(
                    ToolArtifact.conversation_id.in_(ids),
                    ToolArtifact.run_id.in_(legacy_run_ids),
                )
            )
        ).all()
    )
    backend = get_storage_backend()
    for artifact in artifacts:
        for document in db.scalars(
            select(KnowledgeDocument).where(KnowledgeDocument.source == f"artifact:{artifact.id}")
        ).all():
            delete_document(db, document)
        key = artifact_storage_key(artifact)
        if key is not None:
            try:
                backend.delete(key)
            except Exception:
                logger.warning(
                    "conversation artifact blob delete failed",
                    extra={"fields": {"artifact_id": artifact.id}},
                )
        db.delete(artifact)
    return len(artifacts)
