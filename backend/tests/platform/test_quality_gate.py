import pytest

from app.evals.quality_gate import retrieval_metrics
from app.evals.runner import run_suite
from app.evals.schema import EvalSuite
from app.services.knowledge_base.managed_index import ManagedIndex


def test_live_retrieval_gate(client):
    root = "/api/v1/knowledge-bases"
    base = client.post(root, json={"name": "retrieval-eval"}).json()
    url = f"{root}/{base['id']}"
    labels = {}
    for query, body in [
        ("annual leave", "annual leave approval policy"),
        ("travel reimbursement", "travel reimbursement receipt policy"),
        ("payroll", "monthly payroll deposit"),
    ]:
        response = client.post(url + "/documents", json={"name": query, "content": body})
        assert response.status_code == 201
        labels[query] = {response.json()["id"]}
    actual = {}
    for query in labels:
        hits = client.post(url + "/search", json={"query": query}).json()["hits"]
        assert hits[0]["citation"]
        actual[query] = [hit["document_id"] for hit in hits]
    assert retrieval_metrics(labels, actual, 3) == {"recall_at_k": 1, "mrr_at_k": 1}


def test_eval_thresholds(client):
    suite = EvalSuite.model_validate(
        {
            "name": "negative",
            "cases": [
                {
                    "name": "outside reference",
                    "prompt": "test",
                    "mock_reply": "invented",
                    "expect": {
                        "reference_answers": ["verified"],
                        "max_cost_usd": 1,
                        "tool_results": [["echo", "succeeded"]],
                    },
                }
            ],
        }
    )
    report = run_suite(client, suite).to_dict()
    assert report["failed"] == 1 and report["task_completion_rate"] == 0
    assert report["tool_accuracy"] == 0 and report["unsupported_answer_rate"] == 1
    assert report["known_cost_usd"] is None and report["p95_latency_ms"] >= 0
    assert any("budget" in message for message in report["results"][0]["failures"])


def test_index_scope(tmp_path):
    path = tmp_path / "index.db"
    ManagedIndex(path, "tenant", "base").db.close()
    with pytest.raises(ValueError, match="Scope mismatch"):
        ManagedIndex(path, "other", "base")
