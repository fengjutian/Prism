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
import logging
import time
from collections.abc import AsyncGenerator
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

logger = logging.getLogger(__name__)

Queue = asyncio.Queue


class RunChannel:
    """一次运行的广播通道。"""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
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

    def publish(self, event: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            queue.put_nowait(event)

    def close(self) -> None:
        """通知所有订阅者结束（不影响任务本身）。"""
        self._closed = True
        for queue in list(self._subscribers):
            queue.put_nowait(None)
        self._subscribers.clear()


class RunHub:
    def __init__(self) -> None:
        self._channels: dict[str, RunChannel] = {}

    def create(self, run_id: str) -> RunChannel:
        channel = RunChannel(run_id)
        self._channels[run_id] = channel
        return channel

    def get(self, run_id: str) -> RunChannel | None:
        return self._channels.get(run_id)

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


_hub = RunHub()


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
    from app.services.agents.agent_runtime import AgentRuntime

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
            await asyncio.sleep(poll)
    finally:
        session.close()
