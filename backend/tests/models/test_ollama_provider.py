"""Ollama 本地模型适配：NDJSON 流、工具调用、错误映射。"""

import json

import httpx
import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.model_providers.model_gateway import (
    ReasoningDelta,
    StreamDone,
    TextDelta,
    get_model_provider,
)
from app.services.model_providers.ollama_provider import OllamaProvider


def _provider(handler) -> OllamaProvider:
    return OllamaProvider(transport=httpx.MockTransport(handler))


async def _collect(provider, *, tools=None) -> tuple[str, list]:
    text = ""
    calls: list = []
    async for event in provider.stream(
        model="qwen2.5:7b", messages=[{"role": "user", "content": "hi"}], tools=tools
    ):
        if isinstance(event, TextDelta):
            text += event.text
        elif isinstance(event, StreamDone):
            text = event.reply.text
            calls = list(event.reply.tool_calls)
    return text, calls


def test_streams_ndjson_text(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["model"] == "qwen2.5:7b"
        lines = [
            {"message": {"role": "assistant", "content": "你好"}, "done": False},
            {"message": {"role": "assistant", "content": "，世界"}, "done": False},
            {"message": {"role": "assistant", "content": ""}, "done": True},
        ]
        return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())

    import asyncio

    text, calls = asyncio.run(_collect(_provider(handler)))
    assert text == "你好，世界"
    assert calls == []


def test_streams_reasoning_separately_from_text(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(_request: httpx.Request) -> httpx.Response:
        lines = [
            {"message": {"role": "assistant", "thinking": "先想一想"}, "done": False},
            {"message": {"role": "assistant", "content": "答案"}, "done": True},
        ]
        return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())

    import asyncio

    async def collect_events():
        return [
            event
            async for event in _provider(handler).stream(
                model="qwen2.5:7b", messages=[{"role": "user", "content": "hi"}]
            )
        ]

    events = asyncio.run(collect_events())
    assert [event.text for event in events if isinstance(event, ReasoningDelta)] == ["先想一想"]
    assert "".join(event.text for event in events if isinstance(event, TextDelta)) == "答案"


def test_parses_tool_calls_with_object_arguments(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(_request: httpx.Request) -> httpx.Response:
        line = {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "echo", "arguments": {"text": "hi"}}}],
            },
            "done": True,
        }
        return httpx.Response(200, content=json.dumps(line).encode())

    import asyncio

    text, calls = asyncio.run(_collect(_provider(handler)))
    assert text == ""
    assert len(calls) == 1
    assert calls[0].name == "echo"
    assert calls[0].arguments == {"text": "hi"}


def test_tolerates_non_json_lines(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(_request: httpx.Request) -> httpx.Response:
        lines = [
            "这不是 JSON，只是服务端混进来的日志",
            json.dumps({"message": {"content": "ok"}, "done": True}),
        ]
        return httpx.Response(200, content="\n".join(lines).encode())

    import asyncio

    text, _ = asyncio.run(_collect(_provider(handler)))
    assert text == "ok"


def test_http_error_is_mapped(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b'{"error":"model not found"}')

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert excinfo.value.status_code == 502
    assert "Ollama 返回 404" in excinfo.value.message


def test_connection_error_is_mapped(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert excinfo.value.status_code == 502
    assert "无法连接 Ollama" in excinfo.value.message


def test_empty_reply_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps({"done": True}).encode())

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(handler)))
    assert "空回复" in excinfo.value.message


def test_factory_selects_ollama(monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "ollama")
    provider = get_model_provider()
    assert isinstance(provider, OllamaProvider)


def test_missing_base_url_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "ollama_base_url", "")

    import asyncio

    with pytest.raises(AppError) as excinfo:
        asyncio.run(_collect(_provider(lambda _r: httpx.Response(200))))
    assert excinfo.value.status_code == 424
