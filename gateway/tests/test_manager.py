"""调度：闸门、超时、聚合、切分、停机。"""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel

from prism_gateway import (
    BaseChannel,
    BusyError,
    ChannelCapabilities,
    ChannelManager,
    ChannelRef,
    ConfigError,
    InboundMessage,
    MessageEvent,
    OutboundContent,
    Subject,
)


class FakeConfig(BaseModel):
    value: str = "x"


class FakeChannel(BaseChannel):
    """记录发出去的内容；不发网络请求。"""

    kind = "fake"
    label = "Fake"
    description = "测试用"
    config_model = FakeConfig
    capabilities = ChannelCapabilities(max_chars=3)

    def __init__(self, ref: ChannelRef | None = None, config: dict | None = None) -> None:
        super().__init__(ref or ChannelRef(channel_id="c1", kind="fake"), config or {})
        self.sent: list[str] = []
        self.stopped = False

    async def send(self, message: InboundMessage, content: OutboundContent) -> None:
        self.sent.append(content.text)

    async def push(self, external_user_id: str, content: OutboundContent) -> None:
        self.sent.append(content.text)

    async def stop(self) -> None:
        self.stopped = True


def _message(channel_id: str = "c1") -> InboundMessage:
    return InboundMessage(
        channel=ChannelRef(channel_id=channel_id, kind="fake"),
        event_id="e1",
        subject=Subject(external_id="u1"),
        text="hi",
    )


async def _events(*items: MessageEvent):
    for item in items:
        yield item


def test_gate_rejects_when_full_and_recovers_after_release():
    async def scenario():
        manager = ChannelManager(max_inflight=1)
        admission = manager.admission("c1")
        assert manager.inflight("c1") == 1
        with pytest.raises(BusyError):
            manager.admission("c1")
        admission.release()
        admission.release()  # 幂等：重复释放不该把计数打负
        assert manager.inflight("c1") == 0
        another = manager.admission("c1")
        assert manager.inflight("c1") == 1
        another.release()

    asyncio.run(scenario())


def test_run_aggregates_deltas_and_releases_admission():
    async def scenario():
        manager = ChannelManager()
        admission = manager.admission("c1")

        async def processor(message):
            async for event in _events(
                MessageEvent.delta("你"),
                MessageEvent.delta("好"),
                MessageEvent.completed(),
            ):
                yield event

        result = await manager.run(admission, _message(), processor)
        assert result.ok is True
        assert result.reply == "你好"
        assert manager.inflight("c1") == 0

    asyncio.run(scenario())


def test_message_event_overrides_accumulated_deltas():
    async def scenario():
        manager = ChannelManager()

        async def processor(message):
            async for event in _events(
                MessageEvent.delta("半截"),
                MessageEvent.text("完整答案"),
                MessageEvent.completed(),
            ):
                yield event

        result = await manager.run(manager.admission("c1"), _message(), processor)
        assert result.reply == "完整答案"

    asyncio.run(scenario())


def test_error_event_is_terminal_and_reported():
    async def scenario():
        manager = ChannelManager()

        async def processor(message):
            async for event in _events(MessageEvent.delta("部分"), MessageEvent.error("上游挂了")):
                yield event

        result = await manager.run(manager.admission("c1"), _message(), processor)
        assert result.status == "failed"
        assert result.error == "上游挂了"

    asyncio.run(scenario())


def test_processor_exception_becomes_safe_failure():
    async def scenario():
        manager = ChannelManager()

        async def processor(message):
            raise RuntimeError("secret-token-in-message")
            yield  # pragma: no cover

        result = await manager.run(manager.admission("c1"), _message(), processor)
        assert result.status == "failed"
        # 未知异常只留类型名，避免把正文/URL 落进事件记录。
        assert result.error == "RuntimeError"
        assert "secret-token-in-message" not in result.error

    asyncio.run(scenario())


def test_timeout_is_reported_and_admission_released():
    async def scenario():
        manager = ChannelManager(timeout_seconds=0.05)

        async def processor(message):
            await asyncio.sleep(1)
            yield MessageEvent.completed()

        result = await manager.run(manager.admission("c1"), _message(), processor)
        assert result.status == "failed"
        assert "超时" in result.error
        assert manager.inflight("c1") == 0

    asyncio.run(scenario())


def test_generator_cleanup_runs_on_early_exit():
    async def scenario():
        manager = ChannelManager()
        cleaned: list[bool] = []

        async def processor(message):
            try:
                yield MessageEvent.error("暂停")
                yield MessageEvent.completed()
            finally:
                cleaned.append(True)

        await manager.run(manager.admission("c1"), _message(), processor)
        assert cleaned == [True]

    asyncio.run(scenario())


def test_deliver_splits_by_capabilities():
    async def scenario():
        manager = ChannelManager()
        channel = manager.attach(FakeChannel())
        await manager.deliver(_message(), "abcdefg")
        assert channel.sent == ["abc", "def", "g"]

    asyncio.run(scenario())


def test_deliver_skips_empty_reply():
    async def scenario():
        manager = ChannelManager()
        channel = manager.attach(FakeChannel())
        sent = await manager.deliver(_message(), "   ")
        assert sent == 0
        assert channel.sent == []

    asyncio.run(scenario())


def test_push_uses_same_splitting():
    async def scenario():
        manager = ChannelManager()
        channel = manager.attach(FakeChannel())
        count = await manager.push("c1", "u1", "abcdef")
        assert count == 2
        assert channel.sent == ["abc", "def"]

    asyncio.run(scenario())


def test_shutdown_stops_channels():
    async def scenario():
        manager = ChannelManager()
        channel = manager.attach(FakeChannel())
        await manager.shutdown()
        assert channel.stopped is True
        assert manager.attached == 0

    asyncio.run(scenario())


def test_unknown_channel_raises_config_error():
    async def scenario():
        manager = ChannelManager()
        with pytest.raises(ConfigError, match="没有挂到 manager"):
            await manager.deliver(_message("missing"), "x")

    asyncio.run(scenario())
