"""P4 入站 OpenAI 兼容层：契约、流式、错误与开关。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.model_providers.model_gateway import ModelReply, StreamDone, TextDelta


class FakeGateway:
    def __init__(self, *, error: AppError | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error = error

    async def stream(self, *, model: str, messages: list[dict[str, Any]], tools=None) -> AsyncIterator:
        self.calls.append({"model": model, "messages": messages, "tools": tools})
        if self.error is not None:
            raise self.error
        yield TextDelta("你")
        yield TextDelta("好")
        yield StreamDone(ModelReply(text="你好", prompt_tokens=5, completion_tokens=2, provider_id="mock"))


@pytest.fixture(autouse=True)
def inbound_env(monkeypatch):
    monkeypatch.setattr(settings, "gateway_inbound_enabled", True, raising=False)
    monkeypatch.setattr(settings, "gateway_inbound_rate_limit_per_minute", 0, raising=False)
    yield


def _fake(monkeypatch, fake: FakeGateway) -> FakeGateway:
    monkeypatch.setattr("app.api.v1.integrations.openai_compat.build_chat_gateway", lambda db, principal: fake)
    return fake


def test_non_stream_completion(client, monkeypatch):
    fake = _fake(monkeypatch, FakeGateway())
    response = client.post(
        "/v1/chat/completions",
        json={"model": "mock-model", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["content"] == "你好"
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
    assert fake.calls[0]["model"] == "mock-model"


def test_stream_completion_uses_sse(client, monkeypatch):
    _fake(monkeypatch, FakeGateway())
    response = client.post(
        "/v1/chat/completions",
        json={"model": "mock-model", "messages": [{"role": "user", "content": "hi"}], "stream": True},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    lines = [line for line in response.text.splitlines() if line.startswith("data: ")]
    assert lines[-1] == "data: [DONE]"
    chunks = [json.loads(line[6:]) for line in lines[:-1] if line != "data: [DONE]"]
    text = "".join(
        item["choices"][0]["delta"].get("content", "")
        for item in chunks
        if item.get("choices")
    )
    assert text == "你好"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"


def test_disabled_returns_404(client, monkeypatch):
    monkeypatch.setattr(settings, "gateway_inbound_enabled", False, raising=False)
    _fake(monkeypatch, FakeGateway())
    response = client.post(
        "/v1/chat/completions",
        json={"model": "mock-model", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 404


def test_n_greater_than_one_is_rejected(client, monkeypatch):
    _fake(monkeypatch, FakeGateway())
    response = client.post(
        "/v1/chat/completions",
        json={"model": "mock-model", "messages": [{"role": "user", "content": "hi"}], "n": 2},
    )
    assert response.status_code == 400


def test_gateway_error_uses_openai_error_shape(client, monkeypatch):
    fake = _fake(
        monkeypatch,
        FakeGateway(error=AppError(ErrorCode.MODEL_NOT_CONFIGURED, "no route", status_code=424)),
    )
    response = client.post(
        "/v1/chat/completions",
        json={"model": "missing", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 424
    assert response.json()["error"]["code"] == ErrorCode.MODEL_NOT_CONFIGURED
    assert fake.calls
