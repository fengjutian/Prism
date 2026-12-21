"""Deterministic, privacy-preserving checks for generated conversation summaries."""

from __future__ import annotations

import re
from typing import Any

from app.services.knowledge_base.embeddings import LocalHashEmbedding, cosine

_FACT = re.compile(r"(?<!\w)(?:\d[\d,.:/%-]*|https?://\S+)", re.IGNORECASE)
_ENTITY = re.compile(r"\b[A-Z][A-Za-z0-9_-]{2,}\b|[\u4e00-\u9fff]{2,8}")


def evaluate_summary(source: str, summary: str) -> dict[str, Any]:
    """Score semantic coverage and flag facts introduced by the summary."""
    provider = LocalHashEmbedding()
    source_vector, summary_vector = provider.embed([source, summary])
    semantic_similarity = max(0.0, min(1.0, cosine(source_vector, summary_vector)))

    source_facts = set(_FACT.findall(source))
    summary_facts = set(_FACT.findall(summary))
    unsupported_facts = sorted(summary_facts - source_facts)[:20]
    factual_consistency = 1.0 if not summary_facts else 1 - len(unsupported_facts) / len(summary_facts)

    source_entities = set(_ENTITY.findall(source))
    summary_entities = set(_ENTITY.findall(summary))
    entity_coverage = (
        1.0 if not source_entities else len(source_entities & summary_entities) / len(source_entities)
    )
    return {
        "semantic_similarity": round(semantic_similarity, 6),
        "entity_coverage": round(entity_coverage, 6),
        "factual_consistency": round(max(0.0, factual_consistency), 6),
        "unsupported_fact_count": len(unsupported_facts),
    }
