import json

import pytest

from app.evals.runner import run_suite
from app.evals.schema import EvalSuite
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import ModelReply


@pytest.mark.parametrize(
    "verdict,quote,failed",
    [
        ("supported", "15 days", 0),
        ("supported", "20 days", 1),
        ("contradicted", "15 days", 1),
        ("unsupported", "", 1),
    ],
)
def test_evidence_review(client, monkeypatch, verdict, quote, failed):
    async def judge(self, *, model, messages):
        if model != "judge":
            return await original(self, model=model, messages=messages)
        return ModelReply(text=json.dumps([{"sentence": 0, "source": 0, "verdict": verdict, "quote": quote}]))

    original = Gateway.generate
    monkeypatch.setattr(Gateway, "generate", judge)
    suite = EvalSuite.model_validate(
        {
            "name": "review",
            "cases": [
                {
                    "name": "qa",
                    "prompt": "leave?",
                    "mock_reply": "You have fifteen days.",
                    "expect": {"evidence_review": {"model": "judge", "sources": ["Staff have 15 days of leave."]}},
                }
            ],
        }
    )
    report = run_suite(client, suite)
    assert report.failed == failed, report.to_dict()
    if not failed:
        assert report.results[0].evidence_verdicts[0]["quote"] == quote
