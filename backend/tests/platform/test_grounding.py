from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.evals.runner import CaseResult, SuiteReport
from app.services.grounding.checks import collect_receipt, risk_level, validate_claims


def verdict(quote, source=0):
    return [{"sentence": 0, "source": source, "quote": quote, "verdict": "supported"}]


@pytest.mark.parametrize(
    "answer,reason",
    [("年假15天[K2]", "citation"), ("年假16天", "number"), ("年假15万元", "number"), ("年假15天", "")],
)
def test_grounding(answer, reason):
    evidence = {"K1": "员工年假15天"}
    checks, rendered = validate_claims(answer, verdict("年假15天"), evidence, [], 2)
    assert checks[0]["reason"] == reason
    if not reason:
        assert "[K1]" in rendered
    assert "年假" not in str(checks)


def test_receipt_and_live_data(monkeypatch):
    state = SimpleNamespace(agent=SimpleNamespace(id="a"), tool_receipts=[], review_evidence={})
    monkeypatch.setattr(settings, "grounding_tools", {"default": {"a": ["mail"]}})
    outcome = SimpleNamespace(invocation_id="i", tool_name="mail", allowed=True, status="succeeded")
    collect_receipt(state, outcome, '{"status":"blocked"}')
    assert not state.review_evidence
    collect_receipt(
        state,
        outcome,
        '{"status":"succeeded","result":{"operation":"send","target":"Alice",'
        '"receipt_id":"abc","delivery_status":"accepted"}}',
    )
    quote = state.review_evidence["T2"]
    for answer, expected in [("已送达", "unsupported"), ("已受理", "supported")]:
        checks, _ = validate_claims(answer, verdict(quote), state.review_evidence, state.tool_receipts, 4)
        assert checks[0]["verdict"] == expected
    collect_receipt(
        state,
        outcome,
        '{"status":"succeeded","result":{"operation":"send","target":"Alice",'
        '"receipt_id":"abc","delivery_status":"sent"}}',
    )
    receipt = state.review_evidence["T3"]
    mismatch, _ = validate_claims("已发送给Alice", verdict(receipt), state.review_evidence, state.tool_receipts, 4)
    assert mismatch[0]["reason"] == "quote"
    for answer, reason in [("已发送给Alice", ""), ("已发送给Bob", "target"), ("已删除Alice", "receipt")]:
        checks, _ = validate_claims(answer, verdict(receipt, 1), state.review_evidence, state.tool_receipts, 4)
        assert checks[0]["reason"] == reason
    checks, _ = validate_claims("余额450", verdict("450"), {"K1": "450"}, [], 3)
    assert checks[0]["reason"] == "live_data"
    assert risk_level("政策", "已发送", 2) == 4
    assert risk_level("普通问答", "答案", 3) == 3


def test_metrics_denominators():
    report = SuiteReport(suite="checks")
    assert report.to_dict()["hallucination_rate"] is None
    report.results.append(
        CaseResult(
            "example",
            False,
            1,
            evidence_verdicts=[
                {"verdict": v} for v in ("supported", "contradicted", "unsupported", "unverifiable")
            ],
        )
    )
    assert report.to_dict()["faithfulness"] == 0.25
    assert report.to_dict()["hallucination_rate"] == 0.5
