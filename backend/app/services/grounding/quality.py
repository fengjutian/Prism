"""Quality scores from independently labelled samples for an immutable Agent version."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.grounding_records import QualityReport

# metric -> (numerator, denominator, minimum or maximum, direction)
TARGETS = {
    "hallucination_rate": ("hallucinations", "claims", 0.03, "max"),
    "faithfulness": ("supported", "claims", 0.95, "min"),
    "citation_precision": ("correct_citations", "citations", 0.98, "min"),
    "citation_recall": ("cited_claims", "citation_required", 0.95, "min"),
    "tool_grounding": ("correct_tools", "tool_claims", 1.0, "min"),
    "numerical_accuracy": ("correct_numbers", "numeric_claims", 0.99, "min"),
    "abstention_accuracy": ("correct_refusals", "unanswerable", 0.95, "min"),
    "false_refusal_rate": ("false_refusals", "answerable", 0.05, "max"),
    "verification_coverage": ("checked", "claims", 0.98, "min"),
    "task_completion": ("completed", "tasks", 0.95, "min"),
}


def quality_metrics(counts):
    required = {k for n, d, _, _ in TARGETS.values() for k in (n, d)}
    if set(counts) != required or any(type(v) is not int or not 0 <= v <= 10**9 for v in counts.values()):
        raise ValueError("Expected nonnegative integer counts for all quality metrics")
    if counts["hallucinations"] + counts["supported"] > counts["checked"]:
        raise ValueError("Inconsistent claim totals")
    metrics = {}
    failed = []
    for key, (n, d, target, direction) in TARGETS.items():
        if counts[n] > counts[d]:
            raise ValueError(f"Invalid counts for {key}")
        value = counts[n] / counts[d] if counts[d] else None
        metrics[key] = value
        if value is None or (value > target if direction == "max" else value < target):
            failed.append(key)
    return metrics, failed


def enforce_release(db, agent_id, version_id):
    required = settings.grounding_release_agents.get(current_tenant(), [])
    if agent_id not in required and "*" not in required:
        return
    report = db.scalar(
        select(QualityReport)
        .where(QualityReport.agent_id == agent_id, QualityReport.version_id == version_id)
        .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
        .limit(1)
    )
    if not report or report.created_at.replace(tzinfo=UTC) < datetime.now(UTC) - timedelta(days=30):
        raise AppError(ErrorCode.CONFLICT, "Missing or expired quality report", status_code=409)
    _, failed = quality_metrics(report.counts)
    if failed:
        raise AppError(ErrorCode.CONFLICT, "Quality gate failed", status_code=409, details={"failed": failed})
