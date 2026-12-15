from __future__ import annotations

from typing import Any


def assess_subagent_delivery(result: dict[str, Any]) -> dict[str, Any]:
    """评估子专家交付是否足以让主专家直接采用。"""
    status = str(result.get("status") or "completed")
    summary = str(result.get("summary") or "").strip()
    findings = result.get("findings") if isinstance(result.get("findings"), list) else []
    evidence = result.get("evidence") if isinstance(result.get("evidence"), list) else []
    artifacts = result.get("artifacts") if isinstance(result.get("artifacts"), list) else []
    open_questions = result.get("open_questions") if isinstance(result.get("open_questions"), list) else []

    score = 100
    issues: list[str] = []
    if status != "completed":
        score -= 30
        issues.append(f"status_{status}")
    if not summary:
        score -= 40
        issues.append("missing_summary")
    if status == "completed" and not findings and not artifacts:
        score -= 40
        issues.append("missing_findings_or_artifacts")
    if findings and not evidence:
        score -= 25
        issues.append("findings_without_evidence")
    if status == "completed" and open_questions:
        score -= 20
        issues.append("completed_with_open_questions")

    score = max(0, score)
    accepted = status == "completed" and score >= 70 and not open_questions
    return {
        "score": score,
        "accepted": accepted,
        "needs_review": not accepted,
        "issues": issues,
    }
