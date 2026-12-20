"""Compare hybrid retrieval with graph/community-augmented retrieval.

Run from the backend directory::

    python -m evals.graphrag_compare --base-id <id> --cases cases.json

The cases file is a JSON list of ``{"query": "...", "expected_terms": [...]}``.
The script evaluates retrieval only (hit, term recall, MRR, latency) so the
numbers are reproducible without an LLM judge.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import KnowledgeBase
from app.models.knowledge import KnowledgeGraphEntity, KnowledgeGraphRelation
from app.services.knowledge_base import graph, graph_reports
from app.services.knowledge_base.knowledge import search_chunks


@dataclass(frozen=True)
class RetrievalCase:
    query: str
    expected_terms: tuple[str, ...]


def load_cases(path: str | Path) -> list[RetrievalCase]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    cases: list[RetrievalCase] = []
    for item in raw:
        query = str(item.get("query") or "").strip()
        terms = tuple(
            str(term).strip()
            for term in item.get("expected_terms") or []
            if str(term).strip()
        )
        if query and terms:
            cases.append(RetrievalCase(query=query, expected_terms=terms))
    return cases


def score_items(items: list[str], expected_terms: tuple[str, ...]) -> dict[str, float]:
    normalized_items = [str(item).casefold() for item in items]
    terms = [term.casefold() for term in expected_terms if term]
    if not terms:
        return {"hit": 0.0, "recall": 0.0, "mrr": 0.0}
    found: set[str] = set()
    first_rank: int | None = None
    for rank, text in enumerate(normalized_items, 1):
        for term in terms:
            if term in text:
                found.add(term)
                if first_rank is None:
                    first_rank = rank
    return {
        "hit": 1.0 if found else 0.0,
        "recall": len(found) / len(terms),
        "mrr": 1.0 / first_rank if first_rank else 0.0,
    }


def _baseline_items(db, base_id: str, query: str, limit: int) -> list[str]:
    hits = search_chunks(db, knowledge_base_id=base_id, query=query, limit=limit)
    return [hit.text for hit in hits]


def _graph_items(db, base_id: str, query: str, limit: int, include_communities: bool) -> list[str]:
    payload = graph.graph_search(
        db,
        base_id,
        query,
        limit=limit,
        include_communities=include_communities,
    )
    items = [str(fact) for fact in payload.get("facts", [])]
    items.extend(
        f"{community.get('title', '')} {community.get('summary', '')}"
        for community in payload.get("communities", [])
    )
    items.extend(str(chunk.get("text") or "") for chunk in payload.get("chunks", []))
    return items


def run_retrieval_experiment(
    db,
    base_id: str,
    cases: list[RetrievalCase],
    *,
    limit: int = 8,
    include_communities: bool = True,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        started = time.perf_counter()
        baseline = _baseline_items(db, base_id, case.query, limit)
        baseline_ms = (time.perf_counter() - started) * 1000

        started = time.perf_counter()
        graph_items = _graph_items(
            db, base_id, case.query, limit, include_communities
        )
        graph_ms = (time.perf_counter() - started) * 1000

        rows.append(
            {
                "query": case.query,
                "baseline": {
                    **score_items(baseline, case.expected_terms),
                    "latency_ms": round(baseline_ms, 2),
                },
                "graphrag": {
                    **score_items(graph_items, case.expected_terms),
                    "latency_ms": round(graph_ms, 2),
                },
            }
        )
    return _aggregate(rows)


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def mean(side: str, metric: str) -> float:
        if not rows:
            return 0.0
        return round(sum(row[side][metric] for row in rows) / len(rows), 4)

    return {
        "case_count": len(rows),
        "baseline": {
            "hit": mean("baseline", "hit"),
            "recall": mean("baseline", "recall"),
            "mrr": mean("baseline", "mrr"),
            "latency_ms": mean("baseline", "latency_ms"),
        },
        "graphrag": {
            "hit": mean("graphrag", "hit"),
            "recall": mean("graphrag", "recall"),
            "mrr": mean("graphrag", "mrr"),
            "latency_ms": mean("graphrag", "latency_ms"),
        },
        "rows": rows,
    }


def evaluate_community_summaries(db, base_id: str) -> dict[str, Any]:
    rows = graph_reports.list_communities(db, base_id)
    names = {
        row.name_key: row.name or row.name_key
        for row in db.execute(
            select(
                KnowledgeGraphEntity.name_key,
                func.min(KnowledgeGraphEntity.name).label("name"),
            )
            .where(KnowledgeGraphEntity.knowledge_base_id == base_id)
            .group_by(KnowledgeGraphEntity.name_key)
        ).all()
    }
    evaluations: list[dict[str, Any]] = []
    for row in rows:
        summary = (row.summary or "").casefold()
        entity_keys = list(row.entity_keys or [])
        entity_names = [names.get(key, key) for key in entity_keys]
        entity_coverage = (
            sum(1 for name in entity_names if name.casefold() in summary) / len(entity_names)
            if entity_names
            else 1.0
        )
        relations = db.scalars(
            select(KnowledgeGraphRelation.label).where(
                KnowledgeGraphRelation.knowledge_base_id == base_id,
                KnowledgeGraphRelation.source_key.in_(entity_keys),
                KnowledgeGraphRelation.target_key.in_(entity_keys),
            )
        ).all() if entity_keys else []
        labels = {str(label) for label in relations if label}
        relation_coverage = (
            sum(1 for label in labels if label.casefold() in summary) / len(labels)
            if labels
            else 1.0
        )
        evaluations.append(
            {
                "kind": row.kind,
                "title": row.title,
                "level": row.level,
                "length": len(row.summary or ""),
                "entity_coverage": round(entity_coverage, 4),
                "relation_coverage": round(relation_coverage, 4),
            }
        )
    return {
        "count": len(evaluations),
        "avg_entity_coverage": round(
            sum(item["entity_coverage"] for item in evaluations) / len(evaluations), 4
        )
        if evaluations
        else 0.0,
        "avg_relation_coverage": round(
            sum(item["relation_coverage"] for item in evaluations) / len(evaluations), 4
        )
        if evaluations
        else 0.0,
        "rows": evaluations,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-id", required=True)
    parser.add_argument("--cases", required=True)
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--tenant", default="default")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--summary-eval", action="store_true")
    parser.add_argument("--without-communities", action="store_true")
    args = parser.parse_args()

    token = set_tenant(args.tenant)
    try:
        with SessionLocal() as db:
            base = db.get(KnowledgeBase, args.base_id)
            if base is None:
                raise SystemExit("knowledge base not found")
            report: dict[str, Any] = {
                "base_id": args.base_id,
                "retrieval": run_retrieval_experiment(
                    db,
                    args.base_id,
                    load_cases(args.cases),
                    limit=args.limit,
                    include_communities=not args.without_communities,
                ),
            }
            if args.summary_eval:
                report["community_summaries"] = evaluate_community_summaries(
                    db, args.base_id
                )
    finally:
        reset_tenant(token)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
