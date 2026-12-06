"""按连接的令牌桶。

为什么不用现成的限流器：`services/governance/rate_limit.py` 是**按身份**的
分钟级窗口，而 Bridge 要的是**按连接**的秒级窗口——一条连接上跑的是「另一台
实例」而不是一个人。语义不同，混用会让两边的口径互相污染。

实现是单事件循环里的纯内存对象，不加锁：`take()` 之间没有 await，不存在
交错。多 worker 部署时每个 worker 各有一份桶，这符合「限流是保护本进程」
的定位（真正的连接只有一条，所以一份桶就够）。
"""

from __future__ import annotations

import time


class TokenBucket:
    def __init__(self, rate: float, burst: float | None = None) -> None:
        self.rate = max(0.0, float(rate))
        self.capacity = max(1.0, float(burst if burst is not None else rate) or 1.0)
        self._tokens = self.capacity
        self._updated = time.monotonic()

    def take(self, cost: float = 1.0) -> bool:
        """非阻塞取一个令牌；取不到返回 False。`rate <= 0` 表示不限流。"""
        if self.rate <= 0:
            return True
        now = time.monotonic()
        elapsed = now - self._updated
        if elapsed > 0:
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
            self._updated = now
        if self._tokens >= cost:
            self._tokens -= cost
            return True
        return False

    @property
    def tokens(self) -> float:
        return self._tokens
