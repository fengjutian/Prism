from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.services.conversations.dispatcher import ConversationDispatcher


class FakeRuntime:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def respond(self, db, conversation, content, **kwargs):
        self.calls.append(("respond", db, conversation, content, kwargs))
        return "user", "assistant"

    async def respond_stream(self, db, conversation, content, **kwargs):
        self.calls.append(("respond_stream", db, conversation, content, kwargs))
        yield {"type": "delta", "content": "hello"}
        yield {"type": "completed"}


def test_dispatcher_forwards_non_streaming_turn() -> None:
    runtime = FakeRuntime()
    dispatcher = ConversationDispatcher(runtime=runtime)  # type: ignore[arg-type]
    db = object()
    conversation = SimpleNamespace(id="conv_1")

    result = asyncio.run(
        dispatcher.respond(
            db,  # type: ignore[arg-type]
            conversation,  # type: ignore[arg-type]
            "hello",
            mode="plan",
            image_urls=("image://1",),
        )
    )

    assert result == ("user", "assistant")
    assert runtime.calls == [
        (
            "respond",
            db,
            conversation,
            "hello",
            {"mode": "plan", "image_urls": ("image://1",), "attachments": ()},
        )
    ]


def test_dispatcher_preserves_stream_events() -> None:
    runtime = FakeRuntime()
    dispatcher = ConversationDispatcher(runtime=runtime)  # type: ignore[arg-type]
    db = object()
    conversation = SimpleNamespace(id="conv_1")

    async def collect() -> list[dict]:
        return [
            event
            async for event in dispatcher.respond_stream(
                db,  # type: ignore[arg-type]
                conversation,  # type: ignore[arg-type]
                "hello",
            )
        ]

    assert asyncio.run(collect()) == [
        {"type": "delta", "content": "hello"},
        {"type": "completed"},
    ]
    assert runtime.calls == [
        (
            "respond_stream",
            db,
            conversation,
            "hello",
            {"mode": None, "image_urls": (), "attachments": ()},
        )
    ]
