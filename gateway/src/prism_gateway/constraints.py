"""并发闸门与文本切分。

为什么是**闸门**而不是内存队列：IM 平台的每条回调本身就是一次 HTTP 请求，
它已经是一个天然的队列。把消息再塞进进程内队列只会让背压变不可见——
队列满了要么丢消息，要么静默延迟，平台侧都看不到。闸门则把「现在忙」
变成一次 503 + `Retry-After`，平台会重试，消息不丢。

队列留给 P2 的独立进程形态（那里没有请求线程可以充当缓冲）。
"""

from __future__ import annotations

from prism_gateway.errors import BusyError
from prism_gateway.models import ChannelCapabilities


class ConcurrencyGate:
    """按渠道计数的在飞上限。`acquire` 不等待：满了直接失败。

    计数是同步的：事件循环里「读 → 判断 → 加一」之间没有 `await`，
    所以不需要锁；加锁反而会让「满了」这个判断排到别的任务后面。
    """

    def __init__(self, limit: int) -> None:
        self._limit = max(1, int(limit))
        self._inflight: dict[str, int] = {}

    @property
    def limit(self) -> int:
        return self._limit

    def inflight(self, key: str) -> int:
        return self._inflight.get(key, 0)

    def acquire(self, key: str) -> None:
        current = self._inflight.get(key, 0)
        if current >= self._limit:
            raise BusyError(f"渠道 {key} 同时处理的消息已达上限 {self._limit}")
        self._inflight[key] = current + 1

    def release(self, key: str) -> None:
        current = self._inflight.get(key, 0)
        if current <= 1:
            self._inflight.pop(key, None)
        else:
            self._inflight[key] = current - 1

    def snapshot(self) -> dict[str, int]:
        return dict(self._inflight)


def split_text(text: str, capabilities: ChannelCapabilities) -> list[str]:
    """按平台能力切分正文。

    优先在换行处断开（IM 里长文按段落发更可读），找不到换行才硬切。
    切分后每段都满足 `max_chars`，并且在 `max_bytes > 0` 时满足字节上限。
    """
    text = text or ""
    if not text.strip():
        return []

    max_chars = capabilities.max_chars if capabilities.max_chars > 0 else len(text)
    max_bytes = capabilities.max_bytes

    chunks: list[str] = []
    remaining = text
    while remaining:
        window = remaining[:max_chars]
        if max_bytes > 0:
            window = _clip_to_bytes(window, max_bytes)
        if not window:  # 单字符就超字节上限：只能硬塞一个字符，否则死循环
            window = remaining[:1]
        if len(window) < len(remaining):
            cut = _preferred_cut(window)
            if cut > 0:
                window = window[:cut]
        chunks.append(window)
        remaining = remaining[len(window) :]
    return [chunk for chunk in chunks if chunk]


def _clip_to_bytes(text: str, limit: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore")


def _preferred_cut(window: str) -> int:
    """返回一个比 `len(window)` 更小的切点；0 表示不调整。"""
    for separator in ("\n\n", "\n", "。", "！", "？", ". ", "! "):
        index = window.rfind(separator)
        if index >= len(window) // 2:
            return index + len(separator)
    return 0
