"""Model Gateway：Mock 行为、工具调用解析与错误映射。"""

import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.model_capabilities import ModelCapabilities
from app.services.model_providers.model_gateway import (
    MockProvider,
    OpenAICompatibleProvider,
    ReasoningDelta,
    StreamDone,
    TextDelta,
)


def run(coro):
    return asyncio.run(coro)


def _provider(handler) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(transport=httpx.MockTransport(handler))


MESSAGES = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "问题"},
]

TOOLS = [
    {
        "type": "function",
        "function": {"name": "echo", "description": "回显", "parameters": {"type": "object"}},
    }
]


def test_mock_provider_echoes_last_user_message():
    reply = run(MockProvider().generate(model="m", messages=MESSAGES))

    assert "问题" in reply.text
    assert "m" in reply.text
    assert reply.tool_calls == ()


def test_openai_compatible_streams_reasoning_separately_from_text(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    chunks = [
        {"choices": [{"delta": {"reasoning_content": "先"}}]},
        {"choices": [{"delta": {"reasoning": "想一想"}}]},
        {"choices": [{"delta": {"thinking": "。"}}]},
        {"choices": [{"delta": {"reasoning_details": [{"text": "细节"}]}}]},
        {"choices": [{"delta": {"content": "答案"}}]},
    ]
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"

    provider = _provider(
        lambda request: httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})
    )

    async def collect_events():
        return [event async for event in provider.stream(model="m", messages=MESSAGES)]

    events = run(collect_events())
    assert "".join(event.text for event in events if isinstance(event, ReasoningDelta)) == "先想一想。细节"
    assert "".join(event.text for event in events if isinstance(event, TextDelta)) == "答案"
    done = next(event for event in events if isinstance(event, StreamDone))
    assert done.reply.text == "答案"


def test_openai_compatible_success(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"] == "Bearer sk-test"
        payload = json.loads(request.content)
        assert payload["temperature"] == 0.2
        assert {"reasoning", "reasoning_effort", "thinking"}.isdisjoint(payload)
        return httpx.Response(200, json={"choices": [{"message": {"content": "答案"}}]})

    reply = run(_provider(handler).generate(model="m", messages=MESSAGES))
    assert reply.text == "答案"
    assert reply.tool_calls == ()


@pytest.mark.parametrize(
    ("adapter", "mode", "expected"),
    [
        ("openai_reasoning_effort", "enabled", {"reasoning_effort": "high"}),
        ("openai_reasoning_effort", "disabled", {"reasoning_effort": "none"}),
        ("thinking", "disabled", {"thinking": {"type": "disabled"}}),
        ("openrouter", "enabled", {"reasoning": {"enabled": True, "effort": "high"}}),
    ],
)
def test_configured_reasoning_fields(monkeypatch, adapter, mode, expected):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    monkeypatch.setattr(
        settings,
        "model_capabilities",
        {
            "m": ModelCapabilities(adapter=adapter, mode=mode, effort="high"),
        },
    )

    def handler(request):
        payload = json.loads(request.content)
        fields = {"reasoning", "reasoning_effort", "thinking"}
        assert {key: payload[key] for key in fields & payload.keys()} == expected
        assert ("temperature" in payload) == (adapter != "openai_reasoning_effort")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    run(_provider(handler).generate(model="m", messages=MESSAGES))


def test_provider_uses_injected_capability_lookup(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = OpenAICompatibleProvider(
        transport=httpx.MockTransport(handler),
        capability_for=lambda model: ModelCapabilities(
            adapter="openai_reasoning_effort", mode="enabled", effort="medium"
        ),
    )
    run(provider.generate(model="m", messages=MESSAGES))
    assert seen["reasoning_effort"] == "medium"
    assert "temperature" not in seen


@pytest.mark.parametrize("flag", ["embedding", "rerank"])
def test_non_chat_models_are_rejected_before_http(monkeypatch, flag):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    monkeypatch.setattr(settings, "model_capabilities", {"m": ModelCapabilities(**{flag: True})})
    with pytest.raises(AppError) as error:
        run(_provider(lambda _: pytest.fail("Unexpected HTTP request")).generate(model="m", messages=MESSAGES))
    assert error.value.status_code == 422


def test_tools_are_sent_in_payload(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    run(_provider(handler).generate(model="m", messages=MESSAGES, tools=TOOLS))

    assert captured["tools"] == TOOLS
    assert captured["tool_choice"] == "auto"


def test_tool_call_is_parsed(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "echo",
                                        "arguments": '{"text": "hi"}',
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    reply = run(_provider(handler).generate(model="m", messages=MESSAGES, tools=TOOLS))

    assert reply.text == ""
    assert len(reply.tool_calls) == 1
    call = reply.tool_calls[0]
    assert (call.id, call.name) == ("call_1", "echo")
    assert call.arguments == {"text": "hi"}


def test_incompatible_tool_names_round_trip_through_protocol_adapter(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    canonical_name = "browser.capture_layout"
    tools = [
        {
            "type": "function",
            "function": {
                "name": canonical_name,
                "description": "capture",
                "parameters": {"type": "object"},
            },
        }
    ]
    messages = [
        *MESSAGES,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "old_call",
                    "type": "function",
                    "function": {"name": canonical_name, "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "old_call", "content": "done"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        wire_name = payload["tools"][0]["function"]["name"]
        assert wire_name == "browser_capture_layout"
        assert "." not in wire_name
        assert payload["messages"][-2]["tool_calls"][0]["function"]["name"] == wire_name
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_2",
                                    "type": "function",
                                    "function": {"name": wire_name, "arguments": '{"page": 1}'},
                                }
                            ],
                        }
                    }
                ]
            },
        )

    reply = run(_provider(handler).generate(model="m", messages=messages, tools=tools))

    assert reply.tool_calls[0].name == canonical_name
    assert reply.tool_calls[0].arguments == {"page": 1}


def test_invalid_tool_arguments_json_is_provider_error(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "function": {"name": "echo", "arguments": "{not json"},
                                }
                            ],
                        }
                    }
                ]
            },
        )

    with pytest.raises(AppError) as excinfo:
        run(_provider(handler).generate(model="m", messages=MESSAGES, tools=TOOLS))

    assert excinfo.value.code == ErrorCode.MODEL_PROVIDER_ERROR


def test_empty_reply_is_provider_error(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    with pytest.raises(AppError) as excinfo:
        run(_provider(handler).generate(model="m", messages=MESSAGES))

    assert excinfo.value.code == ErrorCode.MODEL_PROVIDER_ERROR


def test_missing_api_key_maps_to_model_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "")

    with pytest.raises(AppError) as excinfo:
        run(_provider(lambda request: httpx.Response(200)).generate(model="m", messages=MESSAGES))

    assert excinfo.value.code == ErrorCode.MODEL_NOT_CONFIGURED
    assert excinfo.value.status_code == 424


def test_upstream_error_status_maps_to_provider_error(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    provider = _provider(lambda request: httpx.Response(500, json={"error": "boom"}))

    with pytest.raises(AppError) as excinfo:
        run(provider.generate(model="m", messages=MESSAGES))

    assert excinfo.value.code == ErrorCode.MODEL_PROVIDER_ERROR
    assert excinfo.value.status_code == 502
    assert excinfo.value.details == {"provider_status": 500}
    # 上游响应体不对外泄露
    assert "boom" not in excinfo.value.message


def test_context_overflow_is_flagged_in_error_details(monkeypatch):
    """超窗要在 details 里单独标出来：摘要降级靠它区分「输入太长」与「限流」。"""
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    provider = _provider(
        lambda request: httpx.Response(
            400, json={"error": {"code": "context_length_exceeded", "message": "too long"}}
        )
    )

    with pytest.raises(AppError) as excinfo:
        run(provider.generate(model="m", messages=MESSAGES))

    assert excinfo.value.details["provider_status"] == 400
    assert excinfo.value.details["context_overflow"] is True
    # 错误码不变：客户端按 code 分支的契约不因这件事改变
    assert excinfo.value.code == ErrorCode.MODEL_PROVIDER_ERROR


def test_timeout_maps_to_504(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout", request=request)

    with pytest.raises(AppError) as excinfo:
        run(_provider(handler).generate(model="m", messages=MESSAGES))

    assert excinfo.value.code == ErrorCode.MODEL_PROVIDER_ERROR
    assert excinfo.value.status_code == 504


def test_malformed_payload_maps_to_provider_error(monkeypatch):
    monkeypatch.setattr(settings, "model_api_key", "sk-test")
    provider = _provider(lambda request: httpx.Response(200, json={"unexpected": True}))

    with pytest.raises(AppError) as excinfo:
        run(provider.generate(model="m", messages=MESSAGES))

    assert excinfo.value.code == ErrorCode.MODEL_PROVIDER_ERROR
