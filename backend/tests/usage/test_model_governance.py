import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import fakeredis
import httpx
import pytest

from app.core.config import FallbackConfig, ProviderConfig, RouteConfig, settings
from app.core.errors import AppError
from app.core.model_governance import ModelGovernancePolicy
from app.services.model_providers.circuit import InProcessCircuitBreaker
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.registry import build_registry
from app.services.usage_reporting import model_governance as mg
from app.services.usage_reporting.quota import QuotaScope


@pytest.fixture
def routes(monkeypatch):
    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(mg, "_client", lambda url: redis)
    monkeypatch.setattr(settings, "model_retry_max_attempts", 1)
    monkeypatch.setattr(
        settings,
        "model_prices",
        json.dumps({"a:large": {"input": 10, "output": 20}, "b:small": {"input": 1, "output": 2}}),
    )
    monkeypatch.setattr(
        settings,
        "model_governance",
        {
            "*": ModelGovernancePolicy(
                strategy="cost",
                daily_tokens=100000,
                daily_cost_micros=1000000,
                departments={"user:u": "design"},
                quality={"a:large": 98, "b:small": 80},
                alert_cost_micros=5,
            )
        },
    )
    return build_registry(
        {
            p: ProviderConfig(
                kind="openai_compatible", base_url=f"https://{p}.example/v1", api_key="test-key-123456"
            )
            for p in ("a", "b")
        },
        [
            RouteConfig(
                match="*", provider="a", model="large", fallbacks=[FallbackConfig(provider="b", model="small")]
            )
        ],
    )


def report(tenant="t"):
    return mg.cost_report(tenant, datetime.now(UTC).date())


def invoke(routes, requests, fail=False):
    def handler(request):
        requests.append(request.url.host)
        if fail and len(requests) == 1:
            return httpx.Response(500, content=b'{"error":"failed"}')
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
                b'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\n'
                b"data: [DONE]\n\n"
            ),
        )

    gateway = Gateway(
        scope=QuotaScope(tenant_id="t", user_id="u"),
        registry=routes,
        transport=httpx.MockTransport(handler),
        breaker=InProcessCircuitBreaker(),
    )

    async def consume():
        return [e async for e in gateway.stream(model="chat", messages=[{"role": "user", "content": "hi"}])]

    return asyncio.run(consume())


def test_gateway_governance(routes, caplog):
    requests = []
    invoke(routes, requests)
    assert requests == ["b.example"]
    data = report()
    assert data["tokens"] == 5 and data["cost"] == 7 and data["held_cost"] == data["held_tokens"] == 0
    assert data["groups"][0]["department"] == "design"
    assert data["groups"][0]["alerts"] == 1 and "gateway_cost_anomaly" in caplog.text
    assert not report("other")["groups"]


def test_rank_and_failover(routes):
    settings.model_governance["*"].strategy = "quality"
    requests = []
    invoke(routes, requests, True)
    assert requests == ["a.example", "b.example"]
    data = report()
    assert data["cost"] == 7 and data["held_cost"] == 0
    assert any(g.get("failed_attempts") == 1 for g in data["groups"])


@pytest.mark.parametrize("field", ["daily_tokens", "daily_cost_micros"])
def test_block_before_dispatch(routes, field):
    setattr(settings.model_governance["*"], field, 0)
    requests = []
    with pytest.raises(AppError) as err:
        invoke(routes, requests)
    assert not requests and err.value.status_code == 429


def test_cheaper_fallback_and_missing_price(routes, monkeypatch):
    settings.model_governance["*"].strategy = "quality"
    monkeypatch.setattr(settings, "model_prices", '{"b:small":{"input":1,"output":2}}')
    requests = []
    invoke(routes, requests)
    assert requests == ["b.example"]
    monkeypatch.setattr(settings, "model_prices", "")
    with pytest.raises(AppError) as err:
        invoke(routes, requests)
    assert err.value.status_code == 429 and len(requests) == 1


def test_atomic_and_idempotent(routes):
    settings.model_governance["*"].daily_tokens = 10
    gov = mg.Governance(QuotaScope(tenant_id="t"), 3, 7)

    def reserve(_):
        try:
            return gov.reserve(routes.candidates("chat")[0])
        except AppError as exc:
            assert exc.status_code == 429
            return None

    with ThreadPoolExecutor(8) as pool:
        holds = [h for h in pool.map(reserve, range(12)) if h]
    assert len(holds) == 1 and report()["held_tokens"] == 10
    holds[0].finish(None, True)
    holds[0].finish(None, True)
    assert report()["tokens"] == 10 and report()["held_tokens"] == 0
    assert report()["groups"][0]["estimated"] == 1


def test_ledger_outage_fails_closed(routes, monkeypatch):
    monkeypatch.setattr(mg, "_client", lambda url: None)
    requests = []
    with pytest.raises(AppError) as err:
        invoke(routes, requests)
    assert not requests and err.value.status_code == 503


def test_price_comparison(routes):
    gov = mg.Governance(QuotaScope(tenant_id="t"), 100, 200)
    rows = mg.candidate_comparison(gov, routes.candidates("chat"))
    assert [(r["route"], r["quality"], r["output_per_million"]) for r in rows] == [
        ("b:small", 80, "2"),
        ("a:large", 98, "20"),
    ]


def test_spike_detection(routes):
    from app.services.model_providers.model_gateway import ModelReply

    settings.model_governance["*"].min_samples = 2
    settings.model_governance["*"].alert_cost_micros = None
    gov = mg.Governance(QuotaScope(tenant_id="t"), 100, 200)
    for n in (1, 1, 10):
        hold = gov.reserve(routes.candidates("chat")[0])
        hold.finish(ModelReply(prompt_tokens=n, completion_tokens=n), True)
    group = report()["groups"][0]
    assert group["alerts"] == 1 and group["last_alert"]["reasons"] == ["spike"]


def test_stream_close(routes):
    def handler(request):
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n'),
        )

    gateway = Gateway(
        scope=QuotaScope(tenant_id="t"),
        registry=routes,
        transport=httpx.MockTransport(handler),
        breaker=InProcessCircuitBreaker(),
    )

    async def consume():
        stream = gateway.stream(model="chat", messages=[{"role": "user", "content": "hi"}])
        await anext(stream)
        assert report()["held_tokens"] > 0
        await stream.aclose()

    asyncio.run(consume())
    assert report()["held_tokens"] == 0 and report()["tokens"] > 0
    assert report()["groups"][0]["estimated"] == 1
