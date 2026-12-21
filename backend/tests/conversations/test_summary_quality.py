from app.services.conversations.summary_quality import evaluate_summary


def test_summary_quality_detects_unsupported_numeric_fact():
    quality = evaluate_summary(
        "Project Atlas shipped 12 tasks on 2026-12-20.",
        "Project Atlas shipped 99 tasks on 2026-12-20.",
    )

    assert quality["semantic_similarity"] > 0
    assert quality["entity_coverage"] > 0
    assert quality["factual_consistency"] < 1
    assert quality["unsupported_fact_count"] == 1


def test_summary_quality_does_not_expose_fact_values():
    quality = evaluate_summary("Budget is 10.", "Budget is 20.")

    assert "unsupported_facts" not in quality
