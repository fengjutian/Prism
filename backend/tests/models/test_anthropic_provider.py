"""Anthropic 适配器：请求体形状、SSE 解析、tool_use、usage 映射、错误映射。

全部用 `httpx.MockTransport` 打桩：不连网，也不装 Anthropic SDK。
"""

import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.core.tenancy import current_tenant, reset_tenant, set_tenant
from app.services.model_providers.anthropic_provider import AnthropicProvider
from app.services.model_providers.model_gateway import ReasoningDelta, StreamDone, TextDelta

MODEL = "claude-sonnet-4-5"


def test_egress_gate_blocks_before_transport_and_is_tenant_scoped(monkeypatch):
    received = []

    def handler(request):
        received.append(request)
        return httpx.Response(403, json={"error": "test response"})

    monkeypatch.setattr(settings, "data_egress_enabled", True)
    monkeypatch.setattr(
        settings,
        "data_egress_allowlist",
        {
            current_tenant(): ["model:https://api.anthropic.test/v1/messages"],
        },
    )
    token = set_tenant("egress-denied")
    try:
        with pytest.raises(AppError) as denied:
            asyncio.run(_collect(_provider(handler)))
        assert denied.value.status_code == 403
        assert received == []
    finally:
        reset_tenant(token)
    with pytest.raises(AppError):
        asyncio.run(_collect(_provider(handler)))
    assert len(received) == 1


def _provider(handler, **kwargs) -> AnthropicProvider:
    return AnthropicProvider(
        transport=httpx.MockTransport(handler),
        base_url="https://api.anthropic.test",
        api_key="sk-ant-test-key",
        **kwargs,
    )


async def _collect(provider, *, messages=None, tools=None):
    text = ""
    calls: list = []
    reply = None
    async for event in provider.stream(
        model=MODEL,
        messages=messages if messages is not None else [{"role": "user", "content": "hi"}],
        tools=tools,
    ):
        if isinstance(event, TextDelta):
            text += event.text
        elif isinstance(event, StreamDone):
            reply = event.reply
            text = event.reply.text
            calls = list(event.reply.tool_calls)
    return text, calls, reply


def _sse(*events) -> bytes:
    lines: list[str] = []
    for event in events:
        lines.append(f"event: {event.get('type', 'message')}")
        lines.append(f"data: {json.dumps(event)}")
        lines.append("")
    return "\n".join(lines).encode()


def _text_stream(text: str = "你好") -> bytes:
    return _sse(
        {
            "type": "message_start",
            "message": {
                "id": "msg_1",
                "role": "assistant",
                "usage": {"input_tokens": 25, "output_tokens": 1},
            },
        },
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": text},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"output_tokens": 15},
        },
        {"type": "message_stop"},
    )


# ---------------------------------------------------------------------------
# 请求形状
# ---------------------------------------------------------------------------


def test_thinking_delta_is_streamed_separately(monkeypatch):
    body = _sse(
        {"type": "message_start", "message": {"id": "msg_1", "usage": {"input_tokens": 5}}},
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "thinking", "thinking": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "thinking_delta", "thinking": "先想一想"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "text", "text": ""},
        },
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "答案"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
        {"type": "message_stop"},
    )
    provider = _provider(
        lambda request: httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )
    )

    async def collect_events():
        messages = [{"role": "user", "content": "hi"}]
        return [event async for event in provider.stream(model=MODEL, messages=messages)]

    events = asyncio.run(collect_events())
    assert [event.text for event in events if isinstance(event, ReasoningDelta)] == ["先想一想"]
    assert [event.text for event in events if isinstance(event, TextDelta)] == ["答案"]
    assert next(event for event in events if isinstance(event, StreamDone)).reply.text == "答案"


def test_request_shape_is_anthropic():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, content=_text_stream(), headers={"content-type": "text/event-stream"})

    import asyncio

    asyncio.run(
        _collect(
            _provider(handler),
            messages=[
                {"role": "system", "content": "你是助手"},
                {"role": "user", "content": "hi"},
            ],
        )
    )

    assert captured["url"] == "https://api.anthropic.test/v1/messages"
    # 鉴权是 x-api-key + 版本头，**不是** Authorization: Bearer。
    assert captured["headers"]["x-api-key"] == "sk-ant-test-key"
    assert captured["headers"]["anthropic-version"] == "2023-06-01"
    assert "authorization" not in captured["headers"]

    body = captured["body"]
    # system 是**顶层字段**，不在 messages 里。
    assert body["system"] == "你是助手"
    assert all(message["role"] != "system" for message in body["messages"])
    # content 是 **block 数组**。
    assert body["messages"][0]["content"] == [{"type": "text", "text": "hi"}]
    assert body["model"] == MODEL
    assert body["stream"] is True
    assert isinstance(body["max_tokens"], int)


def test_tool_definitions_are_converted_to_input_schema():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, content=_text_stream(), headers={"content-type": "text/event-stream"})

    import asyncio

    asyncio.run(
        _collect(
            _provider(handler),
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "echo",
                        "description": "回声",
                        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                    },
                }
            ],
        )
    )

    tool = captured["body"]["tools"][0]
    assert tool["name"] == "echo"
    assert tool["description"] == "回声"
    assert tool["input_schema"]["properties"]["text"]["type"] == "string"
    assert "function" not in tool


def test_tool_results_become_user_tool_result_blocks():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, content=_text_stream(), headers={"content-type": "text/event-stream"})

    import asyncio

    asyncio.run(
        _collect(
            _provider(handler),
            messages=[
                {"role": "user", "content": "hi"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "echo", "arguments": '{"text": "hi"}'},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "name": "echo", "content": "{}"},
            ],
        )
    )

    messages = captured["body"]["messages"]
    assert messages[1]["role"] == "assistant"
    assert messages[1]["content"][0] == {
        "type": "tool_use",
        "id": "call_1",
        "name": "echo",
        "input": {"text": "hi"},
    }
    # 工具结果必须落在 user 消息里，并带 tool_use_id。
    assert messages[2]["role"] == "user"
    assert messages[2]["content"][0]["type"] == "tool_result"
    assert messages[2]["content"][0]["tool_use_id"] == "call_1"


def test_images_become_image_blocks():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, content=_text_stream(), headers={"content-type": "text/event-stream"})

    import asyncio

    asyncio.run(
        _collect(
            _provider(handler, validate_vision=False),
            messages=[
                {
                    "role": "user",
                    "content": "看图",
                    "image_urls": ["data:image/png;base64,AAA", "https://example.com/a.png"],
                }
            ],
        )
    )

    blocks = captured["body"]["messages"][0]["content"]
    assert blocks[1] == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "AAA"},
    }
    assert blocks[2] == {
        "type": "image",
        "source": {"type": "url", "url": "https://example.com/a.png"},
    }


# ---------------------------------------------------------------------------
# 响应解析
# ---------------------------------------------------------------------------


def test_text_stream_is_parsed():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_text_stream(), headers={"content-type": "text/event-stream"})

    import asyncio

    text, calls, reply = asyncio.run(_collect(_provider(handler)))
    assert text == "你好"
    assert calls == []
    assert reply.prompt_tokens == 25
    assert reply.completion_tokens == 15


def test_tool_use_block_becomes_tool_call():
    def handler(_request: httpx.Request) -> httpx.Response:
        stream = _sse(
            {
                "type": "message_start",
                "message": {"usage": {"input_tokens": 30, "output_tokens": 1}},
            },
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "tool_use", "id": "toolu_1", "name": "echo", "input": {}},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": '{"text":'},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": ' "hi"}'},
            },
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 20}},
            {"type": "message_stop"},
        )
        return httpx.Response(200, content=stream, headers={"content-type": "text/event-stream"})

    import asyncio

    text, calls, reply = asyncio.run(_collect(_provider(handler)))
    assert text == ""
    assert len(calls) == 1
    assert calls[0].id == "toolu_1"
    assert calls[0].name == "echo"
    assert calls[0].arguments == {"text": "hi"}
    # usage 用的是 input_tokens / output_tokens，必须映射成平台认识的名字。
    assert reply.prompt_tokens == 30
    assert reply.completion_tokens == 20


def test_non_stream_json_body_is_accepted():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "content": [
                    {"type": "text", "text": "你好"},
                    {"type": "tool_use", "id": "toolu_9", "name": "echo", "input": {"text": "hi"}},
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 12, "output_tokens": 34},
            },
        )

    import asyncio

    text, calls, reply = asyncio.run(_collect(_provider(handler)))
    assert text == "你好"
    assert calls[0].id == "toolu_9"
    assert calls[0].arguments == {"text": "hi"}
    assert reply.prompt_tokens == 12
    assert reply.completion_tokens == 34


def test_missing_usage_stays_unknown():
    """模型没上报 usage 时不能拿字符数去猜。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        stream = _sse(
            {"type": "message_start", "message": {"usage": {}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi"}},
            {"type": "message_stop"},
        )
        return httpx.Response(200, content=stream, headers={"content-type": "text/event-stream"})

    import asyncio

    _text, _calls, reply = asyncio.run(_collect(_provider(handler)))
    assert reply.prompt_tokens is None
    assert reply.completion_tokens is None


# ---------------------------------------------------------------------------
# 错误映射
# ---------------------------------------------------------------------------


def test_http_error_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, json={"error": {"type": "authentication_error", "message": "invalid x-api-key"}}
        )

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert excinfo.value.status_code == 502
    assert excinfo.value.details["provider_status"] == 401
    assert excinfo.value.details["provider_error_type"] == "authentication_error"


def test_error_event_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        stream = _sse({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
        return httpx.Response(200, content=stream, headers={"content-type": "text/event-stream"})

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert excinfo.value.status_code == 502
    assert excinfo.value.details["provider_error_type"] == "overloaded_error"


def test_timeout_is_mapped():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert excinfo.value.status_code == 504


def test_transport_error_is_mapped():
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert excinfo.value.status_code == 502


def test_empty_reply_is_rejected():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=_sse({"type": "message_stop"}),
            headers={"content-type": "text/event-stream"},
        )

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert "空回复" in excinfo.value.message


def test_missing_base_url_is_rejected():
    import asyncio

    provider = AnthropicProvider(transport=httpx.MockTransport(lambda _r: httpx.Response(200)))
    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(provider))
    assert excinfo.value.status_code == 424


def test_embedding_model_cannot_enter_chat(monkeypatch):
    from app.core.model_capabilities import ModelCapabilities

    monkeypatch.setattr(settings, "model_capabilities", {MODEL: ModelCapabilities(embedding=True)})

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_text_stream(), headers={"content-type": "text/event-stream"})

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert excinfo.value.status_code == 422
