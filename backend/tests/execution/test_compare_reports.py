from copy import deepcopy

import pytest

from app.evals.compare import compare_reports


@pytest.mark.parametrize("change", ["same", "regressed", "fixed", "removed", "duplicate", "incomplete", "nan"])
def test_report_comparison(change):
    before = [
        {
            "suite": "tools",
            "total": 2,
            "passed": 2,
            "failed": 0,
            "results": [
                {"name": "a", "passed": True, "run_id": "old", "latency_ms": 2, "cost_usd": 0.1},
                {"name": "b", "passed": True, "run_id": "other", "latency_ms": 4},
            ],
        }
    ]
    after = deepcopy(before)
    rows = after[0]["results"]
    rows.reverse()
    rows[0].update(latency_ms=6, cost_usd=20)
    rows[1].update(run_id="new", cost_usd=0.3)
    if change in {"regressed", "fixed"}:
        suite = before[0] if change == "fixed" else after[0]
        suite.update(passed=1, failed=1)
        suite["results"][0]["passed"] = False
    if change == "removed":
        rows.pop()
        after[0].update(total=1, passed=1)
    if change in {"duplicate", "incomplete", "nan"}:
        if change == "duplicate":
            rows[0]["name"] = "a"
        elif change == "incomplete":
            rows.pop()
        else:
            rows[0]["latency_ms"] = float("nan")
        with pytest.raises(ValueError):
            compare_reports(before, after)
        return
    report = compare_reports(before, after)
    assert report["gate"] == (change in {"same", "fixed"})
    assert report["regressed"] == ([("tools", "b")] if change == "regressed" else [])
    assert report["fixed"] == ([("tools", "a")] if change == "fixed" else [])
    assert report["missing"] == ([("tools", "a")] if change == "removed" else [])
    assert report["metrics"]["p95_latency_ms"]["delta"] == 2
    cost = report["metrics"]["cost_usd"]
    if change == "removed":
        assert cost["pairs"] == 0 and cost["delta"] is None
    else:
        assert cost["pairs"] == 1 and cost["delta"] == pytest.approx(0.2)
