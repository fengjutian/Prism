import hashlib

from app.services.tooling.office.deck import deck_review


def test_final_requires_review_for_each_current_page():
    body = b"deck"
    report = {"pages": [{"page": 1}, {"page": 2}], "passed": True}
    args = {"source_sha256": hashlib.sha256(body).hexdigest(), "require_vision": True}
    missing = report.copy()
    deck_review.final_gate(missing, body, args)
    assert not missing["passed"] and missing["needs_vision"] == [1, 2]
    args["reviews"] = [{"page": n, "scores": deck_review.WEIGHTS.copy(), "action": "none"} for n in (1, 2)]
    valid = report.copy()
    deck_review.final_gate(valid, body, args)
    assert valid["passed"] and valid["review_status"] == "agent_reported"
    args["reviews"][0]["scores"]["composition"] = 2
    deck_review.final_gate(report, body, args)
    assert not report["passed"] and report["needs_vision"] == [1]
