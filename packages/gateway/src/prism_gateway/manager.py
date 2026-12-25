"""调度与出站：超时、并发闸门、增量聚合、按平台能力切分。

宿主只提供两样东西：一个 `processor`（跑 Agent，yield `MessageEvent`）
和一个「这条消息该发给谁」的 `InboundMessage`。其余都在这里：

- 单条消息的处理超时（默认 120 秒）；
- 同渠道在飞上限（满了抛 `BusyError`，宿主翻成 503）；
- `delta` 聚合：平台不支持流式时，只在结束时发一次完整文本；
- 超长切分：按 `max_chars` / `max_bytes`，适配器不再各自截断。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Literal

from prism_gateway.channel import BaseChannel
from prism_gateway.constraints import ConcurrencyGate, split_text
from prism_gateway.errors import ConfigError, DeliveryError, GatewayError
from prism_gateway.models import InboundMessage, MessageEvent, OutboundContent

logger = logging.getLogger(__name__)

Processor = Callable[[InboundMessage], AsyncIterator[MessageEvent]]
ProcessStatus = Literal["succeeded", "failed"]
_ERROR_MAX_CHARS = 500


@dataclass(frozen=True)
class ProcessResult:
    """一次消息处理的结果；宿主据此把事件状态写成 succeeded / failed。"""

    status: ProcessStatus
    reply: str = ""
    error: str = ""
    exception: BaseException | None = None
    sent_parts: int = 0

    @property
    def ok(self) -> bool:
        return self.status == "succeeded"


@dataclass
class Admission:
    """准入凭证：拿到它才允许处理这条消息，处理完必须释放。

    释放是幂等的，因为「去重命中」「渠道已停用」这些提前退出的路径也要释放，
    重复调用一次不该把计数打负。
    """

    channel_id: str
    _gate: ConcurrencyGate
    _released: bool = field(default=False)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self._gate.release(self.channel_id)


def _safe_error(exc: BaseException) -> str:
    """可安全落库的摘要：不带 URL、不带响应原文、不带消息正文。

    已知的两类异常（`GatewayError` / `DeliveryError`）在构造时就保证
    不带凭据与 URL，可以直接用；其它异常只留类型名。
    """
    if isinstance(exc, GatewayError | DeliveryError):
        return f"{type(exc).__name__}: {exc}"[:_ERROR_MAX_CHARS]
    return type(exc).__name__[:_ERROR_MAX_CHARS]


class ChannelManager:
    """渠道实例的容器 + 调度器。

    一个进程一个 manager 就够：渠道实例的配置来自数据库，随用随建，
    `attach` 只是把「当前正在用的实例」按 id 放在这里，方便出站时反查能力。
    """

    def __init__(
        self,
        *,
        timeout_seconds: float = 120.0,
        max_inflight: int = 100,
        close_timeout_seconds: float = 5.0,
    ) -> None:
        self.timeout_seconds = float(timeout_seconds) if timeout_seconds > 0 else 120.0
        self.close_timeout_seconds = close_timeout_seconds
        self._gate = ConcurrencyGate(max_inflight)
        self._channels: dict[str, BaseChannel] = {}

    # ---- 渠道实例 -----------------------------------------------------

    def attach(self, channel: BaseChannel) -> BaseChannel:
        self._channels[channel.ref.channel_id] = channel
        return channel

    def detach(self, channel_id: str) -> None:
        self._channels.pop(channel_id, None)

    def get(self, channel_id: str) -> BaseChannel:
        channel = self._channels.get(channel_id)
        if channel is None:
            raise ConfigError(f"渠道 {channel_id} 没有挂到 manager 上")
        return channel

    @property
    def attached(self) -> int:
        return len(self._channels)

    def inflight(self, channel_id: str) -> int:
        return self._gate.inflight(channel_id)

    # ---- 入站 ---------------------------------------------------------

    def admission(self, channel_id: str) -> Admission:
        """抢占一个在飞名额；满了抛 `BusyError`（宿主应回 503）。"""
        self._gate.acquire(channel_id)
        return Admission(channel_id=channel_id, _gate=self._gate)

    async def run(
        self,
        admission: Admission,
        message: InboundMessage,
        processor: Processor,
    ) -> ProcessResult:
        """跑一次处理器并聚合它吐出的文本。**不发消息**（见 `deliver`）。"""
        text = ""
        error = ""
        exception: BaseException | None = None
        agen: AsyncIterator[MessageEvent] | None = None
        try:
            async with asyncio.timeout(self.timeout_seconds):
                agen = processor(message)
                async for event in agen:
                    if event.kind == "delta":
                        text += event.content
                    elif event.kind == "message":
                        text = event.content
                    elif event.kind == "error":
                        error = event.error_message or "处理器报告失败"
                        break
                    elif event.kind == "completed":
                        break
        except TimeoutError as exc:
            exception = exc
            error = f"处理超时（{self.timeout_seconds:.0f} 秒）"
        except Exception as exc:  # noqa: BLE001 - 宿主处理器不能把进程带崩
            exception = exc
            error = _safe_error(exc)
            logger.warning(
                "channel processor failed",
                extra={"fields": {"channel_id": message.channel.channel_id, "error_type": type(exc).__name__}},
            )
        finally:
            await self._close(agen)
            admission.release()

        if error:
            return ProcessResult(status="failed", error=error, exception=exception)
        return ProcessResult(status="succeeded", reply=text, exception=exception)

    # ---- 出站 ---------------------------------------------------------

    async def deliver(self, message: InboundMessage, text: str) -> int:
        """按平台能力切分并发送回复，返回发出的段数。"""
        channel = self.get(message.channel.channel_id)
        parts = split_text(text, channel.capabilities)
        for part in parts:
            await channel.send(message, OutboundContent.from_text(part))
        return len(parts)

    async def push(self, channel_id: str, external_user_id: str, text: str) -> int:
        """主动推送（不运行 Agent）。切分规则与回复一致。"""
        channel = self.get(channel_id)
        parts = split_text(text, channel.capabilities)
        for part in parts:
            await channel.push(external_user_id, OutboundContent.from_text(part))
        return len(parts)

    async def shutdown(self) -> None:
        """优雅停机：停掉长连接类渠道，清空实例。"""
        for channel in list(self._channels.values()):
            try:
                await channel.stop()
            except Exception:  # noqa: BLE001 - 停机不该因为一个渠道失败而卡住
                logger.warning(
                    "channel stop failed",
                    extra={"fields": {"channel_id": channel.ref.channel_id}},
                )
        self._channels.clear()

    async def _close(self, agen: AsyncIterator[MessageEvent] | None) -> None:
        """显式关闭生成器：处理器写在 `finally` 里的清理必须被执行。"""
        if agen is None:
            return
        try:
            async with asyncio.timeout(self.close_timeout_seconds):
                await agen.aclose()  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - 清理失败只记日志
            logger.warning("channel processor cleanup failed")
