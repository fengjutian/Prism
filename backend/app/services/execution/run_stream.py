"""在途运行的广播通道。

要解决的问题：客户端断开不能让运行跟着死。原来的实现里 HTTP 生成器**就是**执行体，
``GeneratorExit`` 一到运行就被标记为失败，重连也无从续起。

现在的分工是：

- 运行本身跑在一个独立 ``asyncio.Task`` 里，自带数据库会话；
- HTTP 生成器只订阅一个队列，断开时只是退订，任务继续跑完；
- 重连方可以按 `seq` 回放已落库的事件（见 `/runs/{id}/events/stream`）。

注意：事件里的**增量文本不落库**，所以重连能拿到生命周期事件与最终消息，
但拿不回断流前已经流出的那段文字——这一点必须如实写在文档里。

本模块同时是 SSE 与 WebSocket **共用**的编排层：
`start_run_stream()` 负责「建通道 → 订阅 → 起任务 → 广播 → 收尾」，
`replay_run_events()` 负责按游标回放已落库事件。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncGenerator
from functools import partial
from importlib import import_module
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.request_context import principal_key_id_var, run_id_var
from app.db.session import SessionLocal
from app.models.entities import Conversation, Run, RunEvent
from app.services.conversations.chat_attachments import PreparedAttachment
from app.services.execution.runs import record_stream_failure

_load_agent_runtime = partial(import_module, "app.services.agents.runtime.agent_runtime")
_load_asyncio = partial(import_module, "redis.asyncio")

logger = logging.getLogger(__name__)

Queue = asyncio.Queue


class _RedisRunBus:
    """Redis pub/sub bridge: local publish plus remote fanout across replicas."""

    def __init__(
        self,
        hub: RunHub,
        *,
        redis_url: str,
        prefix: str,
        redis_client: Any | None = None,
    ) -> None:
        self._hub = hub
        self._redis_url = redis_url
        self._prefix = prefix
        self._instance_id = uuid4().hex
        self._redis = redis_client
        self._pubsub: Any | None = None
        self._started = False
        self._listener_task: asyncio.Task | None = None
        self._publisher_task: asyncio.Task | None = None
        self._outbound: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()

    @property
    def started(self) -> bool:
        return self._started

    async def start(self) -> None:
        if self._started:
            return
        if self._redis is None:
            Redis = _load_asyncio().Redis

            self._redis = Redis.from_url(self._redis_url, decode_responses=True)
        self._pubsub = self._redis.pubsub()
        await self._pubsub.psubscribe(f"{self._prefix}*")
        self._started = True
        self._listener_task = asyncio.create_task(self._listen(), name="run-stream-redis-listen")
        self._publisher_task = asyncio.create_task(self._publish_loop(), name="run-stream-redis-publish")

    async def _listen(self) -> None:
        assert self._pubsub is not None
        try:
            async for message in self._pubsub.listen():
                if message.get("type") != "pmessage":
                    continue
                channel = str(message.get("channel") or "")
                if not channel.startswith(self._prefix):
                    continue
                run_id = channel[len(self._prefix) :]
                if not run_id:
                    continue
                try:
                    payload = json.loads(message.get("data"))
                except (TypeError, ValueError):
                    continue
                if not isinstance(payload, dict) or payload.get("origin") == self._instance_id:
                    continue
                event = payload.get("event")
                if isinstance(event, dict):
                    self._hub.deliver_remote(run_id, event)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("run stream redis listener failed")

    def publish(self, run_id: str, event: dict[str, Any]) -> None:
        self._outbound.put_nowait((run_id, event))

    async def _publish_loop(self) -> None:
        assert self._redis is not None
        while True:
            run_id, event = await self._outbound.get()
            payload = json.dumps(
                {"origin": self._instance_id, "event": event},
                ensure_ascii=False,
                default=str,
            )
            try:
                await self._redis.publish(f"{self._prefix}{run_id}", payload)
            except Exception:
                logger.exception("run stream redis publish failed")

    async def close(self) -> None:
        self._started = False
        tasks = (self._listener_task, self._publisher_task)
        for task in tasks:
            if task is not None:
                task.cancel()
        for task in tasks:
            if task is not None:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        if self._pubsub is not None:
            with contextlib.suppress(Exception):
                close = getattr(self._pubsub, "aclose", None)
                if close is not None:
                    await close()
                else:
                    await self._pubsub.close()
        if self._redis is not None:
            with contextlib.suppress(Exception):
                await self._redis.aclose()


class RunChannel:
    """一次运行的广播通道。"""

    def __init__(self, run_id: str, remote: _RedisRunBus | None = None) -> None:
        self.run_id = run_id
        self._remote = remote
        self.task: asyncio.Task | None = None
        self.conversation_id: str | None = None
        self.principal_key_id: str | None = None
        self._subscribers: set[Queue] = set()
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def subscribe(self) -> Queue:
        queue: Queue = asyncio.Queue()
        if self._closed:
            # 已经结束：立刻给订阅者一个终止信号
            queue.put_nowait(None)
            return queue
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: Queue) -> None:
        self._subscribers.discard(queue)

    def deliver_local(self, event: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            queue.put_nowait(event)

    def publish(self, event: dict[str, Any]) -> None:
        self.deliver_local(event)
        if self._remote is not None:
            self._remote.publish(self.run_id, event)

    def close(self) -> None:
        """通知所有订阅者结束（不影响任务本身）。"""
        self._closed = True
        for queue in list(self._subscribers):
            queue.put_nowait(None)
        self._subscribers.clear()


class RunHub:
    def __init__(
        self,
        *,
        backend: str = "memory",
        redis_url: str = "",
        prefix: str = "prism:run:",
        redis_client: Any | None = None,
    ) -> None:
        self._channels: dict[str, RunChannel] = {}
        self._remote: _RedisRunBus | None = None
        if backend == "redis" and redis_url:
            self._remote = _RedisRunBus(
                self,
                redis_url=redis_url,
                prefix=prefix,
                redis_client=redis_client,
            )

    async def start(self) -> None:
        if self._remote is not None:
            await self._remote.start()

    def create(self, run_id: str) -> RunChannel:
        channel = self._channels.get(run_id)
        if channel is None or channel.closed:
            channel = RunChannel(run_id, remote=self._remote)
            self._channels[run_id] = channel
        return channel

    def attach(self, run_id: str) -> RunChannel:
        """Get or create a channel for following a run (possibly from another replica)."""
        return self.create(run_id)

    def get(self, run_id: str) -> RunChannel | None:
        return self._channels.get(run_id)

    def deliver_remote(self, run_id: str, event: dict[str, Any]) -> None:
        channel = self._channels.get(run_id)
        if channel is not None:
            channel.deliver_local(event)

    def discard(self, run_id: str) -> None:
        self._channels.pop(run_id, None)

    def active_count(self) -> int:
        return len(self._channels)

    async def close_all(self) -> None:
        """应用退出：取消所有在途运行，避免半截任务。"""
        channels = list(self._channels.values())
        self._channels.clear()

        for channel in channels:
            channel.close()
            if channel.task is not None and not channel.task.done():
                channel.task.cancel()

        for channel in channels:
            if channel.task is None:
                continue
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await channel.task
        if self._remote is not None:
            await self._remote.close()


_hub = RunHub(
    backend=settings.run_stream_backend,
    redis_url=settings.redis_url,
    prefix=settings.run_stream_redis_prefix,
)


def get_run_hub() -> RunHub:
    return _hub


def new_run_id() -> str:
    """一次运行的主键。"""
    return f"run_{uuid4().hex}"


def _persist_completed_event(session: Session, run_id: str, event: dict) -> None:
    """把「完成」事件落库，重连方靠它拿到最终消息。"""
    # 必须先 flush：session 是 autoflush=False 的，否则 max(seq) 看不到
    # 本次运行刚追加、还没写盘的事件，新事件会复用同一个 seq。
    session.flush()
    next_seq = (session.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run_id)) or 0) + 1
    session.add(RunEvent(run_id=run_id, seq=next_seq, type="completed", payload=event))


async def start_run_stream(
    *,
    conversation_id: str,
    user_content: str,
    principal_key_id: str,
    run_id: str | None = None,
    mode: str | None = None,
    image_urls: tuple[str, ...] = (),
    attachments: tuple[PreparedAttachment, ...] = (),
) -> AsyncGenerator[dict[str, Any], None]:
    """跑一次流式运行，把事件逐条吐出来。

    编排搬自 `api/routes.py` 的 SSE 端点，SSE 与 WebSocket 共用这一份：

    1. `hub.create(run_id)` 建通道；
    2. **先 `subscribe()` 再 `create_task()`**——Mock provider 可能在
       响应开始迭代前就跑完，届时事件会被发进「还不存在的订阅者」而丢失
       （队列本身是缓冲）；
    3. 运行任务独立跑：自带数据库会话，`publish` 是广播；
    4. 结束（含异常）时 `channel.close()` + `hub.discard(run_id)`。

    客户端断开只会让本生成器退出（退订），**不会取消运行任务**——
    运行会继续跑完并落库，之后可用 `/runs/{id}/events/stream` 回放。
    """
    # 延迟导入：agent_runtime 依赖本模块（取事件总线），顶层互相 import 会成环。
    AgentRuntime = _load_agent_runtime().AgentRuntime

    hub = get_run_hub()
    run_id = run_id or new_run_id()
    channel = hub.create(run_id)
    channel.conversation_id = conversation_id
    channel.principal_key_id = principal_key_id

    async def run_and_publish() -> None:
        run_token = run_id_var.set(run_id)
        principal_token = principal_key_id_var.set(principal_key_id)
        session = SessionLocal()
        try:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None:
                channel.publish(
                    {"type": "error", "code": ErrorCode.NOT_FOUND, "message": "Conversation not found"}
                )
                return

            async for event in AgentRuntime().respond_stream(
                session,
                conversation,
                user_content,
                mode=mode,
                image_urls=image_urls,
                attachments=attachments,
            ):
                if event.get("type") == "completed":
                    _persist_completed_event(session, run_id, event)
                channel.publish(event)
                # 增量文本不落库；其余事件逐条提交，重连方才能看到进展
                if event.get("type") not in ("delta", "reasoning.delta"):
                    session.commit()
        except asyncio.CancelledError:
            session.rollback()
            channel.publish({"type": "error", "code": "run_cancelled", "message": "任务已停止"})
            raise
        except AppError as exc:
            # 业务错误（如 guardrail_blocked）保留稳定错误码；不要把 400 说成 500。
            session.rollback()
            channel.publish({"type": "error", "code": exc.code, "message": exc.message})
        except Exception as exc:
            logger.exception("stream run failed", extra={"fields": {"run_id": run_id}})
            record_stream_failure(session, run_id, exc)
            channel.publish({"type": "error", "code": ErrorCode.INTERNAL_ERROR, "message": "服务器内部错误"})
        finally:
            session.close()
            channel.close()
            hub.discard(run_id)
            principal_key_id_var.reset(principal_token)
            run_id_var.reset(run_token)

    # 必须先订阅再启动任务：Mock provider 可能在响应开始迭代前就
    # 跑完，届时事件会被发进「还不存在的订阅者」而丢失。队列本身是缓冲。
    queue = channel.subscribe()
    channel.task = asyncio.create_task(run_and_publish())

    try:
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event
    finally:
        # 客户端断开只会退订，不会取消运行任务
        channel.unsubscribe(queue)


async def replay_run_events(
    run_id: str,
    *,
    after: int = 0,
    poll_seconds: float | None = None,
    max_seconds: float | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """回放某次运行**已落库**的事件，并跟随到终态。

    与 SSE 端点 `api/v1/execution/run.py` 的回放同一套口径：游标 `after` 之后的
    `RunEvent` 逐条吐出；运行仍在进行时持续轮询跟随，终态或超时后以
    `stream.end` 收尾。

    每条事件都带 `seq`（落库序号），`stream.end` 的 `seq` 是最后吐出的序号，
    客户端可以拿它当下一次续传的游标。

    注意：**增量文本不落库**，重连能拿到生命周期事件与最终消息，
    但拿不回断流前已经流出的那段文字。
    """
    poll = settings.run_stream_poll_seconds if poll_seconds is None else poll_seconds
    deadline = time.monotonic() + (settings.run_stream_max_seconds if max_seconds is None else max_seconds)

    # 回放期间运行任务在写，独立会话 + WAL 保证两者不互相阻塞
    session = SessionLocal()
    hub = get_run_hub()
    channel = hub.attach(run_id)
    queue = channel.subscribe()
    emitted = after
    try:
        while True:
            rows = session.scalars(
                select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.seq > emitted).order_by(RunEvent.seq)
            ).all()
            for row in rows:
                emitted = row.seq
                yield {**row.payload, "type": row.type, "seq": row.seq}

            # 结束只读事务，避免长时间持有快照
            session.commit()

            run = session.get(Run, run_id)
            status = run.status if run is not None else "missing"
            if status != "running":
                yield {"type": "stream.end", "run_id": run_id, "status": status, "seq": emitted}
                return
            if time.monotonic() > deadline:
                yield {
                    "type": "stream.end",
                    "run_id": run_id,
                    "status": status,
                    "reason": "timeout",
                    "seq": emitted,
                }
                return
            # 增量文本不落库；在途运行通过 hub（Redis 模式下跨副本）补发。
            try:
                live = await asyncio.wait_for(queue.get(), timeout=poll)
            except TimeoutError:
                continue
            if live is None:
                continue
            if isinstance(live, dict) and live.get("type") in ("delta", "reasoning.delta"):
                yield live
    finally:
        channel.unsubscribe(queue)
        if channel.task is None:
            hub.discard(run_id)
        session.close()
