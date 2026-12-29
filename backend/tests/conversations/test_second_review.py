import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.config import GroundingPolicy, settings
from app.services.agents.delivery import online_review


@pytest.mark.parametrize(
    "peer,threshold,rewrite,expected,calls",
    [
        ("supported", 0, True, "verified", 2),
        ("unsupported", 0, False, "rejected", 2),
        ("unsupported", 4, False, "verified", 1),
        ("error", 0, True, "unavailable", 2),
        ("unsupported", 0, True, "corrected", 4),
    ],
)
def test_second_review(monkeypatch, peer, threshold, rewrite, expected, calls):
    policy = GroundingPolicy(second_model="peer", cross_check_from=threshold, allow_rewrite=rewrite)
    monkeypatch.setattr(settings, "grounding_policies", {"default": {"a": policy}})
    models = []

    async def judge(answer, review, **kwargs):
        models.append(review.model)
        verdict = peer if len(models) == 2 else "supported"
        if verdict == "error":
            raise TimeoutError
        return [{"sentence": 0, "source": 0, "quote": answer, "verdict": verdict}]

    monkeypatch.setattr(online_review, "review_answer", judge)
    gateway = SimpleNamespace(generate=AsyncMock(return_value=SimpleNamespace(text="blue")))
    state = SimpleNamespace(
        agent=SimpleNamespace(id="a"),
        run_id="r",
        user_content="color",
        review_evidence={"K1": "sky blue"},
        source_links={},
        tool_receipts=[],
        recorder=Mock(),
    )
    result = asyncio.run(online_review.verify_response(gateway, state, "primary", "sky blue", db=None))
    assert state.verification["outcome"] == expected
    assert models == (["primary", "peer"] * 2)[:calls]
    assert gateway.generate.await_count == int(expected == "corrected")
    assert state.recorder.event.call_args.kwargs["disagreement"] == (peer == "unsupported" and calls > 1)
    if expected in {"unavailable", "rejected"}:
        assert result == online_review.ABSTAIN
