"""把一条隧道请求就地派发给**本进程的 ASGI 应用**。

为什么不是 `httpx` 打本机端口：

- 打本机端口要先知道自己的 base_url（反代 / 多 worker 下经常不知道），
  还会多一次网络往返与一条新的失败路径；
- 就地调用 `app(scope, receive, send)` 复用同一套中间件、依赖注入、
  限流与租户过滤——这正是 §4.4「不要为 Bridge 发明第二套权限模型」想要的。

代价：必须自己构造 ASGI scope，并自己消费 `send` 消息。这里用「队列 +
生产者任务」把 `send` 变成异步生成器，从而**支持流式响应**（SSE 逐块转发），
而不是等整个响应体缓冲完。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

logger = logging.getLogger(__name__)


def _build_scope(
    *,
    method: str,
    path: str,
    query_string: str = "",
    headers: dict[str, str] | None = None,
    client: tuple[str, int] = ("bridge", 0),
) -> dict[str, Any]:
    raw_headers: list[tuple[bytes, bytes]] = [
        (b"host", b"bridge.local"),
        (b"x-forwarded-proto", b"http"),
        (b"x-bridge", b"1"),
    ]
    for key, value in (headers or {}).items():
        raw_headers.append((key.lower().encode("latin-1"), str(value).encode("latin-1")))
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1", "replace"),
        "query_string": (query_string or "").encode("latin-1", "replace"),
        "root_path": "",
        "headers": raw_headers,
        "client": client,
        "server": ("bridge", 0),
    }


async def iter_dispatch(
    app: Any,
    *,
    method: str,
    path: str,
    query_string: str = "",
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> AsyncIterator[dict[str, Any]]:
    """派发一条请求，按到达顺序产出事件：

    - `{"event": "start", "status": int, "headers": [(bytes, bytes)]}`
    - `{"event": "chunk", "data": bytes}`
    - `{"event": "error", "message": str}`（应用内部异常，映射成 502）

    消费方提前退出时（对端断开），生产者任务会被 cancel——**但已经开始的运行
    不会被取消**，这与「断开只退订、不取消运行」的既有语义一致。
    """
    scope = _build_scope(method=method, path=path, query_string=query_string, headers=headers)
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    body_sent = False
    # 请求体交完之后，应用若还在读 receive（流式请求体），让它停在这里。
    never = asyncio.Event()

    async def receive() -> dict[str, Any]:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await never.wait()
        return {"type": "http.disconnect"}  # pragma: no cover - 语义占位

    async def send(message: dict[str, Any]) -> None:
        await queue.put(message)

    async def run() -> None:
        try:
            await app(scope, receive, send)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 应用异常不能把整条 WS 拖死
            logger.warning("bridge dispatch failed", exc_info=True)
            await queue.put({"type": "bridge.error", "message": str(exc)})
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())
    try:
        while True:
            message = await queue.get()
            if message is None:
                break
            kind = message.get("type")
            if kind == "http.response.start":
                yield {
                    "event": "start",
                    "status": int(message.get("status", 502)),
                    "headers": message.get("headers", []),
                }
            elif kind == "http.response.body":
                data = message.get("body", b"") or b""
                if data:
                    yield {"event": "chunk", "data": data}
            elif kind == "bridge.error":
                yield {"event": "error", "message": message.get("message", "dispatch failed")}
    finally:
        if not task.done():
            task.cancel()
        with contextlib.suppress(BaseException):
            await task
