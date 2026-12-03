"""契约层：模型与错误。这一层不该依赖任何 IO。"""

from __future__ import annotations

import dataclasses

import pytest

from prism_gateway import (
    ChannelCapabilities,
    ChannelRef,
    ContentPart,
    GatewayError,
    InboundMessage,
    MessageEvent,
    OutboundContent,
    Subject,
)


def _message(**overrides) -> InboundMessage:
    payload = {
        "channel": ChannelRef(channel_id="c1", kind="dingtalk"),
        "event_id": "e1",
        "subject": Subject(external_id="staff-1"),
        "text": "hi",
    }
    payload.update(overrides)
    return InboundMessage(**payload)


def test_message_events_have_stable_constructors():
    assert MessageEvent.delta("a").kind == "delta"
    assert MessageEvent.text("b").kind == "message"
    assert MessageEvent.completed().kind == "completed"
    failed = MessageEvent.error("boom")
    assert failed.kind == "error"
    # 字段名必须与 `error()` 构造器错开，否则 dataclass 会把方法当默认值。
    assert failed.error_message == "boom"
    assert failed.content == ""


def test_inbound_message_is_immutable_and_exposes_alias():
    message = _message()
    with pytest.raises(dataclasses.FrozenInstanceError):
        message.text = "changed"  # type: ignore[misc]
    assert message.external_user_id == "staff-1"
    assert message.received_at.tzinfo is not None


def test_capabilities_defaults_are_conservative():
    capabilities = ChannelCapabilities()
    assert capabilities.streaming is False
    assert capabilities.media is False
    assert capabilities.max_chars == 4000
    assert capabilities.max_bytes == 0
    assert capabilities.typing is False


def test_outbound_content_from_text():
    content = OutboundContent.from_text("hello")
    assert content.text == "hello"
    assert content.parts == ()
    assert ContentPart(kind="text", text="x").size == 0


def test_gateway_error_carries_status_and_code():
    error = GatewayError("boom", status_code=403, code="forbidden")
    assert error.status_code == 403
    assert error.code == "forbidden"
    assert str(error) == "boom"
    assert error.details is None
    assert error.headers is None
