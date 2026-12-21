"""MCP 连接池。

为什么之前是「每次调用起一个进程」：简单可靠。代价是每次工具调用都要付一次
进程启动 + 握手，高频调用时很明显。

池化的两个关键约束：

1. **一个连接同一时刻只能被一个调用使用**。stdio 上的 JSON-RPC 是有状态的单通道，
   两个并发请求会让响应交错。因此按服务器名加锁**串行化**，而不是维护一个
   无序的「可用连接队列」。
2. **出过协议错误的连接必须丢弃**。stdin/stdout 的帧一旦错位，后续响应可能永远
   对不上，复用只会把错误扩散给下一个调用。

空闲超过 `idle_seconds` 的连接在下次获取时回收，避免长期占着子进程。

**池的 key 带着配置指纹**（服务器名 + command/args/env/timeout/url/headers
的哈希）：同一个服务器名改了命令行、环境变量、地址或请求头，就必须重连，
而不是复用旧连接——旧连接用的还是上一份配置。

**两种传输各自缓存各自的东西**：stdio 缓存的是子进程，streamable-http
缓存的是客户端（``httpx.AsyncClient``）。http 没有「进程僵死」那回事，
但照样按 `idle_seconds` 回收客户端——不关的 http 客户端会漏连接。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from app.core.config import McpServerConfig, settings
from app.services.connectors.hosted import HostedConnectorClient, hosted_kind_from_command
from app.services.integrations.mcp_client import McpClient, McpError, McpHttpClient, McpStdioClient
from app.services.integrations.mcp_servers import McpServerSpec, fingerprint_of

logger = logging.getLogger(__name__)


def pool_key(server_name: str, config: McpServerConfig | McpServerSpec) -> str:
    """池的 key：服务器名 + 配置指纹。"""
    return f"{server_name}#{fingerprint_of(config)}"


def server_of_key(key: str) -> str:
    """从池的 key 里取出服务器名。指纹是十六进制，不含分隔符，所以从右边切。"""
    return key.rsplit("#", 1)[0]


@dataclass
class _Entry:
    client: McpClient | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_used: float = field(default_factory=time.monotonic)


class McpPool:
    def __init__(self, *, idle_seconds: float = 60.0) -> None:
        self._idle_seconds = idle_seconds
        self._entries: dict[str, _Entry] = {}
        self._guard = asyncio.Lock()
        # 测试用：统计真实创建的连接数（stdio 子进程 / http 客户端）
        self.spawn_count = 0

    async def _entry(self, key: str) -> _Entry:
        async with self._guard:
            entry = self._entries.get(key)
            if entry is None:
                entry = _Entry()
                self._entries[key] = entry
            return entry

    @staticmethod
    def _is_alive(client: McpClient | None) -> bool:
        if client is None:
            return False
        return client.is_alive()

    @staticmethod
    def _build_client(
        config: McpServerConfig | McpServerSpec, *, timeout: float
    ) -> McpClient:
        """按传输建客户端：**url 非空 ⇒ streamable-http，否则 stdio**。

        http 的单请求超时另有一道上限（``settings.mcp_http_timeout_seconds``），
        取它与服务器自己声明的 timeout 的较小值。
        """
        hosted_kind = hosted_kind_from_command(str(config.command or ""))
        if hosted_kind:
            return HostedConnectorClient(kind=hosted_kind, credentials=dict(config.env or {}))
        url = str(getattr(config, "url", "") or "").strip()
        if url:
            http_timeout = min(settings.mcp_http_timeout_seconds, float(config.timeout_seconds))
            return McpHttpClient(
                url=url,
                headers=dict(getattr(config, "headers", {}) or {}),
                timeout=http_timeout,
            )
        return McpStdioClient(
            command=config.command,
            args=list(config.args),
            env=dict(config.env),
            # 读超时作为兜底，比整体预算宽松，让外层 wait_for 先触发
            timeout=timeout + 5.0,
        )

    @asynccontextmanager
    async def session(
        self, server_name: str, config: McpServerConfig | McpServerSpec, *, timeout: float
    ) -> AsyncIterator[McpClient]:
        # key 里带着配置指纹：配置变了就是另一条连接，不会复用旧进程。
        key = pool_key(server_name, config)
        # 同一个服务器换了配置，旧指纹那条进程跑的还是上一份配置，直接关掉。
        await self._drop_other_fingerprints(server_name, keep_key=key)
        entry = await self._entry(key)

        async with entry.lock:
            stale = entry.client is not None and (
                not self._is_alive(entry.client)
                # 用 >= 让 idle_seconds=0 表达「不保留空闲连接」
                or time.monotonic() - entry.last_used >= self._idle_seconds
            )
            if stale:
                logger.info("mcp connection recycled", extra={"fields": {"server": server_name}})
                await self._close_quietly(entry.client)
                entry.client = None

            if entry.client is None:
                client = self._build_client(config, timeout=timeout)
                self.spawn_count += 1
                try:
                    await asyncio.wait_for(client.start(), timeout=timeout)
                except Exception:
                    await self._close_quietly(client)
                    raise
                entry.client = client

            client = entry.client
            try:
                yield client
            except McpError:
                # 协议帧可能已错位：丢掉连接，下次重连
                logger.warning(
                    "mcp connection dropped after protocol error",
                    extra={"fields": {"server": server_name}},
                )
                await self._close_quietly(client)
                entry.client = None
                raise
            finally:
                entry.last_used = time.monotonic()

    async def reset(self, server_name: str) -> None:
        """丢弃某个服务器的连接（例如调用超时后，响应可能还在路上）。

        按**服务器名**匹配，所以该服务器在池里的所有指纹（历史配置）都会清掉。
        """
        entries = await self._entries_of(server_name)
        for entry in entries:
            async with entry.lock:
                if entry.client is not None:
                    await self._close_quietly(entry.client)
                    entry.client = None

    async def _entries_of(self, server_name: str) -> list[_Entry]:
        """取某个服务器名下的全部连接条目。"""
        async with self._guard:
            return [entry for key, entry in self._entries.items() if server_of_key(key) == server_name]

    async def _drop_other_fingerprints(self, server_name: str, *, keep_key: str) -> None:
        """关掉同一个服务器**其它指纹**的连接。

        配置改了（换了命令行或环境变量）之后，旧进程跑的还是上一份配置，
        留着既占资源又容易让人误以为还在用旧配置。
        """
        stale: list[tuple[str, _Entry]] = []
        async with self._guard:
            for key, entry in self._entries.items():
                if key != keep_key and server_of_key(key) == server_name:
                    stale.append((key, entry))
        for key, entry in stale:
            async with entry.lock:
                if entry.client is not None:
                    await self._close_quietly(entry.client)
                    entry.client = None
            async with self._guard:
                if self._entries.get(key) is entry:
                    del self._entries[key]

    async def reconcile(self, valid_names: set[str]) -> int:
        """关掉清单里已经不存在的服务器的连接。

        服务器被运维删掉（或被卸载）之后，池里那条连接就不该继续留着：
        它占着一个子进程，而且配置可能已经变了。返回关掉的连接数。
        """
        stale: list[tuple[str, _Entry]] = []
        async with self._guard:
            for key, entry in self._entries.items():
                if server_of_key(key) not in valid_names:
                    stale.append((key, entry))

        closed = 0
        for key, entry in stale:
            async with entry.lock:
                if entry.client is not None:
                    await self._close_quietly(entry.client)
                    entry.client = None
                    closed += 1
            async with self._guard:
                if self._entries.get(key) is entry:
                    del self._entries[key]
        return closed

    async def close_all(self) -> None:
        async with self._guard:
            entries = list(self._entries.values())
            self._entries.clear()
        for entry in entries:
            await self._close_quietly(entry.client)

    @staticmethod
    async def _close_quietly(client: McpClient | None) -> None:
        if client is None:
            return
        try:
            await asyncio.shield(client.close())
        except Exception:  # pragma: no cover - 关闭失败不该影响调用方
            logger.debug("mcp close failed", exc_info=True)


# 进程范围内共享一个池；关闭时由 lifespan 统一回收
_pool: McpPool | None = None


def get_mcp_pool() -> McpPool:
    global _pool
    if _pool is None:
        _pool = McpPool(idle_seconds=settings.mcp_idle_seconds)
    return _pool
