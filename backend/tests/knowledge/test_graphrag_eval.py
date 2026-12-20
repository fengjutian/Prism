"""GraphRAG comparison harness metrics."""

from __future__ import annotations

from evals import graphrag_compare


def test_score_items_reports_hit_recall_and_mrr():
    score = graphrag_compare.score_items(
        ["intro", "budget policy", "finance"],
        ("budget", "finance"),
    )
    assert score["hit"] == 1.0
    assert score["recall"] == 1.0
    assert score["mrr"] == 0.5


def test_llm_judge_parser_clamps_scores():
    result = graphrag_compare._parse_judgement(
        '{"correctness": 7, "groundedness": 0, "completeness": 3}'
    )
    assert result["correctness"] == 5.0
    assert result["groundedness"] == 1.0
    assert result["completeness"] == 3.0


def test_llm_judge_aggregate_scores():
    rows = [
        {
            "baseline": {"scores": {"correctness": 3, "groundedness": 4, "completeness": 2}},
            "graphrag": {"scores": {"correctness": 5, "groundedness": 5, "completeness": 4}},
        }
    ]
    result = graphrag_compare._aggregate_judge(rows)
    assert result["baseline"]["correctness"] == 3.0
    assert result["graphrag"]["completeness"] == 4.0


def test_retrieval_experiment_aggregates_baseline_and_graphrag(monkeypatch):
    monkeypatch.setattr(graphrag_compare, "_baseline_items", lambda *args, **kwargs: ["alpha"])
    monkeypatch.setattr(graphrag_compare, "_graph_items", lambda *args, **kwargs: ["beta"])
    result = graphrag_compare.run_retrieval_experiment(
        None,
        "kb",
        [graphrag_compare.RetrievalCase(query="q", expected_terms=("alpha",))],
    )
    assert result["baseline"]["hit"] == 1.0
    assert result["graphrag"]["hit"] == 0.0
    assert result["rows"][0]["query"] == "q"
