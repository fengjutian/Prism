from __future__ import annotations

import json
from time import perf_counter
from typing import Any

_HIGH_RISK_TERMS = (
    "金额",
    "付款",
    "合同",
    "法律",
    "医疗",
    "安全",
    "删除",
    "发布",
    "发送",
    "转账",
    "权限",
    "隐私",
)
_MEDIUM_RISK_TERMS = ("分析", "比较", "核验", "报告", "文件", "数据", "价格", "方案")


def _list_field(value: Any) -> list[Any]:
    """把外部 JSON 字段收窄成列表，避免宽松类型在调用点反复推断。"""
    return value if isinstance(value, list) else []


def classify_subagent_task_risk(task: str) -> dict[str, Any]:
    """用稳定、可解释的规则判断是否应自动启用质量门。"""
    high_hits = [term for term in _HIGH_RISK_TERMS if term in task]
    medium_hits = [term for term in _MEDIUM_RISK_TERMS if term in task]
    level = "high" if high_hits else "medium" if medium_hits else "low"
    return {
        "level": level,
        "reasons": high_hits or medium_hits,
        "requires_quality": level == "high",
    }


def assess_subagent_delivery(
    result: dict[str, Any],
    *,
    require_criteria: bool = False,
    expected_criteria: list[str] | None = None,
    verified_artifacts: set[str] | None = None,
) -> dict[str, Any]:
    """评估子专家交付是否足以让主专家直接采用。"""
    status = str(result.get("status") or "completed")
    summary = str(result.get("summary") or "").strip()
    findings = _list_field(result.get("findings"))
    evidence = _list_field(result.get("evidence"))
    artifacts = _list_field(result.get("artifacts"))
    open_questions = _list_field(result.get("open_questions"))
    claims = _list_field(result.get("claims"))
    criteria = _list_field(result.get("criteria"))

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
    if any(not item.get("evidence") for item in claims if isinstance(item, dict)):
        score -= 25
        issues.append("claims_without_evidence")
    if require_criteria and not criteria:
        score -= 30
        issues.append("missing_criteria_evaluation")
    if any(not item.get("passed") for item in criteria if isinstance(item, dict)):
        score -= 30
        issues.append("failed_acceptance_criteria")

    if artifacts and any(not isinstance(a, str) or a not in (verified_artifacts or set()) for a in artifacts):
        issues.append("unverified_artifacts")
        score -= 35
    if require_criteria and criteria:
        supported = {
            c.get("criterion")
            for c in criteria
            if isinstance(c, dict)
            and c.get("passed") is True
            and isinstance(c.get("criterion"), str)
            and any(isinstance(e, str) and e.strip() for e in _list_field(c.get("evidence")))
        }
        incomplete = len(supported) != len(criteria) or (
            expected_criteria and not supported.issuperset(expected_criteria)
        )
        if incomplete and "failed_acceptance_criteria" not in issues:
            issues.append("unsupported_acceptance_criteria")
            score -= 35
    score = max(0, score)
    accepted = status == "completed" and score >= 70 and not open_questions and not issues
    return {
        "score": score,
        "accepted": accepted,
        "needs_review": not accepted,
        "issues": issues,
    }


def build_subagent_quality_retry_task(task: str, quality: dict[str, Any]) -> str:
    """根据首次交付缺口生成一次定向修正任务。"""
    issues = _list_field(quality.get("issues"))
    issue_text = "、".join(str(item) for item in issues) or "交付未达到质量门"
    return (
        f"请重新完成同一子任务：{task}\n\n"
        f"首次交付存在这些问题：{issue_text}。"
        "请补齐缺失信息，尤其是可核验的 evidence、明确的 findings 或 artifacts，"
        "把每项 claim 与 evidence 绑定，并逐条填写 criteria 的 passed、evidence 和 reason。"
        "按既定 result_contract 返回 JSON，不要只解释为什么缺失。"
    )


def build_independent_review_task(task: str, result: dict[str, Any]) -> str:
    """为独立审查专家生成只读核验任务。"""
    return (
        "你是独立审查专家，不要重做任务，也不要默认信任执行者。\n"
        f"原始子任务：{task}\n\n"
        "请核查每条 claim 是否被 evidence 支持、criteria 是否真的通过、是否存在遗漏或矛盾。"
        "只返回 JSON：verdict 取 approved/revise/rejected，另含 summary、issues、evidence_checks。\n\n"
        f"待审查结果：\n```json\n{json.dumps(result, ensure_ascii=False, indent=2)}\n```"
    )


def normalize_independent_review(text: str) -> dict[str, Any]:
    """归一化独立审查结果；无法解析时要求人工复核。"""
    candidate = text.strip()
    if candidate.startswith("```") and candidate.endswith("```"):
        candidate = "\n".join(candidate.splitlines()[1:-1]).strip()
    try:
        parsed = json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    verdict = parsed.get("verdict")
    if verdict not in {"approved", "revise", "rejected"}:
        verdict = "revise"
    issues = parsed.get("issues") if isinstance(parsed.get("issues"), list) else []
    checks = parsed.get("evidence_checks") if isinstance(parsed.get("evidence_checks"), list) else []
    return {
        "verdict": verdict,
        "summary": str(parsed.get("summary") or text).strip(),
        "issues": [str(item).strip() for item in issues if str(item).strip()][:50],
        "evidence_checks": [item for item in checks if isinstance(item, dict)][:50],
    }


def classify_delivery_failures(quality: dict[str, Any], review: dict[str, Any] | None) -> list[dict[str, Any]]:
    """把质量问题转换为稳定的恢复分类。"""
    categories = {
        "missing_summary": ("incomplete_output", True),
        "missing_findings_or_artifacts": ("incomplete_output", True),
        "findings_without_evidence": ("unsupported_claim", True),
        "claims_without_evidence": ("unsupported_claim", True),
        "missing_criteria_evaluation": ("incomplete_criteria", True),
        "failed_acceptance_criteria": ("incomplete_criteria", True),
        "completed_with_open_questions": ("unresolved_questions", True),
    }
    failures: list[dict[str, Any]] = []
    for issue in quality.get("issues", []):
        category, recoverable = categories.get(str(issue), ("execution_incomplete", False))
        failures.append({"code": str(issue), "category": category, "recoverable": recoverable})
    if review and review.get("verdict") in {"revise", "rejected"}:
        failures.append(
            {
                "code": f"independent_review_{review['verdict']}",
                "category": "independent_review",
                "recoverable": review["verdict"] == "revise",
            }
        )
    return failures


def execution_metrics(*, started_at: float, run_count: int, quality: dict[str, Any]) -> dict[str, Any]:
    return {
        "duration_ms": max(0, round((perf_counter() - started_at) * 1000)),
        "expert_runs": run_count,
        "quality_score": quality.get("score", 0),
        "accepted": bool(quality.get("accepted")),
    }
