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


def build_subagent_quality_retry_task(task: str, quality: dict[str, Any]) -> str:
    """根据首次交付缺口生成一次定向修正任务。"""
    issues = quality.get("issues") if isinstance(quality.get("issues"), list) else []
    issue_text = "、".join(str(item) for item in issues) or "交付未达到质量门"
    return (
        f"请重新完成同一子任务：{task}\n\n"
        f"首次交付存在这些问题：{issue_text}。"
        "请补齐缺失信息，尤其是可核验的 evidence、明确的 findings 或 artifacts，"
        "并按既定 result_contract 返回 JSON。不要只解释为什么缺失。"
    )
