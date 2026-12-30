"""Request-local progress for builtin workers dispatched with asyncio.to_thread."""

import asyncio
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event

from app.services.execution.executor_client import ExecutorLogLine


@dataclass
class Work:
    scope: tuple
    emit: Callable[[str], None]
    stopped: Event = field(default_factory=Event)
    snapshots: set = field(default_factory=set)
    resumed: set[int] = field(default_factory=set)
    simplified: set[int] = field(default_factory=set)
    built: set[int] = field(default_factory=set)

    def update(self, stage, done, total):
        if self.stopped.is_set():
            raise asyncio.CancelledError
        self.emit(f"progress:{stage}:{done}:{total}")


current: ContextVar[Work | None] = ContextVar("tool_work", default=None)


@contextmanager
def track(scope, sink):
    loop = asyncio.get_running_loop()

    def emit(text):
        if sink:
            loop.call_soon_threadsafe(sink, ExecutorLogLine(stream="stdout", text=text))

    work = Work(scope, emit)
    token = current.set(work)
    try:
        yield work
    finally:
        work.stopped.set()
        current.reset(token)
