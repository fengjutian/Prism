import asyncio
import json

import httpx

from app.core.config import FallbackConfig, ProviderConfig, RouteConfig, settings
from app.core.model_capabilities import ModelCapabilities
from app.services.model_providers.gateway import Gateway
from app.services.model_providers.registry import reset_registry
from app.services.tooling.office.deck.deck_intent import model_contract


def test_failover_recomputes_deck_schema_for_identically_named_models(monkeypatch):
    monkeypatch.setattr(settings, "model_retry_max_attempts", 1)
    providers = {
        key: ProviderConfig(kind="openai_compatible", base_url=f"https://{key}.example/v1", api_key="sk-test")
        for key in ("first", "second")
    }
    monkeypatch.setattr(settings, "model_providers", providers)
    route = RouteConfig(
        match="*", provider="first", model="shared", fallbacks=[FallbackConfig(provider="second", model="shared")]
    )
    monkeypatch.setattr(settings, "model_routes", [route])
    monkeypatch.setattr(
        settings,
        "model_capabilities",
        {
            "first/shared": ModelCapabilities(ppt_schema="compact"),
            "second/shared": ModelCapabilities(ppt_schema="full"),
        },
    )
    params, _ = model_contract({"properties": {"slides": {"items": {"properties": {"elements": {}}}}}})
    tools = [{"type": "function", "function": {"name": "ppt.create_deck", "parameters": params}}]
    received = {}

    def respond(request):
        schema = json.loads(request.content)["tools"][0]["function"]["parameters"]
        received[request.url.host] = schema["properties"]["slides"]["items"]["properties"]
        if request.url.host == "first.example":
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    reset_registry()
    try:
        gateway = Gateway(transport=httpx.MockTransport(respond))
        reply = asyncio.run(
            gateway.generate(model="logical", messages=[{"role": "user", "content": "ppt"}], tools=tools)
        )
        assert reply.text == "ok"
        assert "elements" not in received["first.example"]
        assert "elements" in received["second.example"]
        assert all("data" in fields for fields in received.values())
    finally:
        reset_registry()
