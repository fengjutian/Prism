import asyncio

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.core.errors import AppError
from app.evals.faults import Fault, FaultPlan
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.model_gateway import ModelProvider, TextDelta


@pytest.mark.parametrize(
    ("kind", "partial", "attempts"),
    [
        ("400", False, 1),
        ("401", False, 1),
        ("timeout", False, 1),
        ("429", False, 2),
        ("500", False, 2),
        ("502", False, 2),
        ("503", False, 2),
        ("first_response_timeout", False, 2),
        ("503", True, 1),
    ],
)
def test_gateway_failure_boundary(monkeypatch, kind, partial, attempts):
    monkeypatch.setattr(settings, "model_retry_max_attempts", 2)
    plan = FaultPlan([Fault(target="model", attempt=i + 1, kind=kind) for i in range(attempts)])
    emitted = []

    class Provider(ModelProvider):
        async def stream(self, *, model, messages, tools=None):
            if partial:
                yield TextDelta(text="fragment")
            plan.hit("model")
            raise AssertionError("Unexpected additional request")

    async def run():
        gateway = Gateway(provider_override=Provider())
        async for event in gateway.stream(model="mock", messages=[{"role": "user", "content": "test"}]):
            if isinstance(event, TextDelta):
                emitted.append(event.text)

    with pytest.raises(AppError):
        asyncio.run(run())
    plan.verify()
    assert emitted == (["fragment"] if partial else [])
    assert plan.attempts["model"] == attempts


def test_fault_schedule_is_scoped_and_consumed_once():
    plan = FaultPlan(
        [
            Fault(target="network", kind="disconnect", attempt=2),
            Fault(target="worker", kind="cancel", attempt=1),
            Fault(target="tool", kind="timeout", attempt=1),
        ]
    )
    plan.hit("network")
    with pytest.raises(AssertionError):
        plan.verify()
    with pytest.raises(asyncio.CancelledError):
        plan.hit("worker")
    with pytest.raises(TimeoutError):
        plan.hit("tool")
    with pytest.raises(ConnectionError):
        plan.hit("network")
    plan.hit("network")
    plan.verify()


def test_invalid_or_duplicate_fault_is_rejected():
    with pytest.raises(ValidationError):
        Fault.model_validate({"target": "database", "attempt": 1, "kind": "503"})
    rule = Fault(target="model", attempt=1, kind="429")
    with pytest.raises(ValueError, match="Duplicate"):
        FaultPlan([rule, rule])
