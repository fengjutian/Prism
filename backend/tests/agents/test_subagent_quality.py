from app.services.agents.collaboration.subagent_quality import (
    assess_subagent_delivery,
    classify_delivery_failures,
    classify_subagent_task_risk,
)


def test_complete_evidenced_delivery_is_accepted():
    quality = assess_subagent_delivery(
        {
            "status": "completed",
            "summary": "完成价格核验",
            "findings": ["A 比 B 便宜"],
            "evidence": ["官方定价页"],
            "artifacts": [],
            "open_questions": [],
        }
    )

    assert quality == {"score": 100, "accepted": True, "needs_review": False, "issues": []}


def test_plain_text_compatible_delivery_requires_review():
    quality = assess_subagent_delivery(
        {
            "status": "completed",
            "summary": "库存 7 件",
            "findings": [],
            "evidence": [],
            "artifacts": [],
            "open_questions": [],
        }
    )

    assert quality["score"] == 60
    assert quality["accepted"] is False
    assert quality["needs_review"] is True
    assert quality["issues"] == ["missing_findings_or_artifacts"]


def test_unsupported_findings_and_open_questions_reduce_quality():
    quality = assess_subagent_delivery(
        {
            "status": "completed",
            "summary": "初步完成",
            "findings": ["可能存在风险"],
            "evidence": [],
            "artifacts": [],
            "open_questions": ["是否需要复核"],
        }
    )

    assert quality["score"] == 55
    assert quality["accepted"] is False
    assert quality["issues"] == ["findings_without_evidence", "completed_with_open_questions"]


def test_required_criteria_and_claim_evidence_are_enforced():
    quality = assess_subagent_delivery(
        {
            "status": "completed",
            "summary": "已完成",
            "findings": ["价格更低"],
            "evidence": ["价格页"],
            "artifacts": [],
            "open_questions": [],
            "claims": [{"claim": "价格更低", "evidence": [], "confidence": 0.8}],
            "criteria": [{"criterion": "核验含税价", "passed": False, "evidence": [], "reason": "未查到"}],
        },
        require_criteria=True,
    )

    assert quality["accepted"] is False
    assert quality["score"] == 45
    assert quality["issues"] == ["claims_without_evidence", "failed_acceptance_criteria"]


def test_high_risk_task_automatically_requires_quality():
    risk = classify_subagent_task_risk("审核合同金额并发送给客户")
    assert risk["level"] == "high"
    assert risk["requires_quality"] is True
    assert risk["reasons"] == ["金额", "合同", "发送"]


def test_quality_issues_have_stable_failure_categories():
    failures = classify_delivery_failures(
        {"issues": ["claims_without_evidence", "missing_criteria_evaluation"]},
        {"verdict": "revise"},
    )
    assert failures == [
        {"code": "claims_without_evidence", "category": "unsupported_claim", "recoverable": True},
        {
            "code": "missing_criteria_evaluation",
            "category": "incomplete_criteria",
            "recoverable": True,
        },
        {"code": "independent_review_revise", "category": "independent_review", "recoverable": True},
    ]
