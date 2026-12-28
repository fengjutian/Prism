from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.evals import is_eval_agent_name
from app.models.agents import Agent
from app.models.base import now_utc
from app.models.entities import ExpertPerformanceEvent, RunEvent
from app.services.agents.delivery.task_review import profile as task_profile


@dataclass(slots=True)
class ExpertScorecard:
    agent_id: str
    agent_name: str
    samples: int
    accepted_rate: float
    average_quality: float
    retry_rate: float
    review_rate: float
    average_duration_ms: int
    score: float
    confidence: float


def record_performance(
    db: Session,
    *,
    agent_id: str,
    reviewer_agent_id: str | None,
    run_id: str,
    task_risk: str,
    quality: dict[str, Any],
    retry_count: int,
    reviewed: bool,
    metrics: dict[str, Any],
    failures: list[dict[str, Any]],
) -> ExpertPerformanceEvent:
    existing = db.scalar(select(ExpertPerformanceEvent).where(ExpertPerformanceEvent.run_id == run_id))
    if existing is not None:
        return existing
    event = ExpertPerformanceEvent(
        agent_id=agent_id,
        reviewer_agent_id=reviewer_agent_id,
        run_id=run_id,
        task_risk=task_risk,
        quality_score=max(0, min(100, int(quality.get("score") or 0))),
        accepted=bool(quality.get("accepted")),
        retried=retry_count > 0,
        reviewed=reviewed,
        expert_runs=max(1, int(metrics.get("expert_runs") or 1)),
        duration_ms=max(0, int(metrics.get("duration_ms") or 0)),
        failure_codes=[str(item.get("code")) for item in failures if item.get("code")][:50],
    )
    db.add(event)
    db.flush()
    return event


def scorecards(db: Session, *, days: int = 90) -> list[ExpertScorecard]:
    since = now_utc() - timedelta(days=max(1, min(days, 365)))
    events = list(
        db.scalars(
            select(ExpertPerformanceEvent)
            .where(ExpertPerformanceEvent.created_at >= since)
            .order_by(ExpertPerformanceEvent.created_at.desc())
        )
    )
    agents = {item.id: item.name for item in db.scalars(select(Agent))}
    grouped: dict[str, list[ExpertPerformanceEvent]] = {}
    for event in events:
        grouped.setdefault(event.agent_id, []).append(event)
    cards: list[ExpertScorecard] = []
    for agent_id, rows in grouped.items():
        samples = len(rows)
        accepted_rate = sum(row.accepted for row in rows) / samples
        average_quality = sum(row.quality_score for row in rows) / samples
        retry_rate = sum(row.retried for row in rows) / samples
        review_rate = sum(row.reviewed for row in rows) / samples
        average_duration_ms = round(sum(row.duration_ms for row in rows) / samples)
        raw_score = accepted_rate * 55 + average_quality * 0.35 + (1 - retry_rate) * 10
        confidence = min(1.0, samples / 20)
        score = 50 + (raw_score - 50) * confidence
        cards.append(
            ExpertScorecard(
                agent_id=agent_id,
                agent_name=agents.get(agent_id, "已删除专家"),
                samples=samples,
                accepted_rate=round(accepted_rate, 4),
                average_quality=round(average_quality, 2),
                retry_rate=round(retry_rate, 4),
                review_rate=round(review_rate, 4),
                average_duration_ms=average_duration_ms,
                score=round(score, 2),
                confidence=round(confidence, 4),
            )
        )
    return sorted(cards, key=lambda item: (item.score, item.samples), reverse=True)


def _terms(text: str) -> set[str]:
    words = set(re.findall("[a-z0-9]+", text.lower()))
    for chunk in re.findall("[一-鿿]+", text):
        words.update(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return words


def domain_profiles(db: Session, days: int = 90):
    since = now_utc() - timedelta(days=max(1, min(days, 365)))
    rows = db.execute(
        select(
            ExpertPerformanceEvent.agent_id,
            ExpertPerformanceEvent.run_id,
            ExpertPerformanceEvent.accepted,
            RunEvent.payload,
        )
        .join(RunEvent, RunEvent.run_id == ExpertPerformanceEvent.run_id)
        .where(ExpertPerformanceEvent.created_at >= since, RunEvent.type == "task.intent")
        .order_by(RunEvent.created_at.desc())
        .limit(5000)
    )
    profiles = {}
    seen = set()
    for agent_id, run_id, accepted, payload in rows:
        domain = payload.get("intent")
        if run_id in seen or domain not in ("code", "research", "document", "action"):
            continue
        seen.add(run_id)
        counts = profiles.setdefault(agent_id, {}).setdefault(domain, {"samples": 0, "accepted": 0})
        counts["samples"] += 1
        counts["accepted"] += int(accepted)
    return profiles


def recommend(
    db: Session, *, days: int = 90, limit: int = 5, task: str | None = None, candidates: set[str] | None = None
) -> list[ExpertScorecard]:
    query = select(Agent)
    if candidates is not None:
        query = query.where(Agent.id.in_(candidates))
    agents = {a.id: a for a in db.scalars(query) if not is_eval_agent_name(a.name)}
    cards = {c.agent_id: c for c in scorecards(db, days=days) if c.agent_id in agents}
    terms = _terms(task or "")
    if candidates is not None:
        for a in agents.values():
            cards.setdefault(a.id, ExpertScorecard(a.id, a.name, 0, 0, 0, 0, 0, 0, 50, 0))
    if terms:
        for a in agents.values():
            profile = " ".join([a.name, a.description or "", *(a.skill_names or []), *(a.tool_names or [])])
            hits = terms & _terms(profile)
            if hits:
                card = cards.setdefault(a.id, ExpertScorecard(a.id, a.name, 0, 0, 0, 0, 0, 0, 50, 0))
                card.score = round(0.4 * card.score + 60 * len(hits) / len(terms), 2)
            elif a.id in cards:
                cards[a.id].score = round(cards[a.id].score * 0.4, 2)
    domain = task_profile(task or "")["intent"]
    if domain != "chat":
        for agent_id, profile_data in domain_profiles(db, days).items():
            stats = profile_data.get(domain)
            if stats and agent_id in cards:
                adjustment = 20 * (2 * stats["accepted"] - stats["samples"]) / (stats["samples"] + 5)
                cards[agent_id].score = round(min(100, max(0, cards[agent_id].score + adjustment)), 2)
    return sorted(cards.values(), key=lambda c: c.score, reverse=True)[: max(1, min(limit, 20))]
