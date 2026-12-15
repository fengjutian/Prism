from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar, cast

from sqlalchemy.exc import OperationalError

from .errors import WriteQueueClosed, WriteQueueFull, WriteResultTimeout

logger = logging.getLogger(__name__)

ResultT = TypeVar("ResultT")
SessionT = TypeVar("SessionT", bound="SessionProtocol")


class SessionProtocol(Protocol):
    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class RetryPolicy:
    """Retry only transient SQLite writer contention, never arbitrary failures."""

    delays: tuple[float, ...] = (0.05, 0.1, 0.2)

    def should_retry(self, error: BaseException) -> bool:
        return isinstance(error, OperationalError) and "database is locked" in str(error).lower()


@dataclass
class _WorkItem(Generic[SessionT, ResultT]):
    operation: Callable[[SessionT], ResultT]
    future: Future[ResultT]


_STOP = object()


class SqliteWriteQueue(Generic[SessionT]):
    """Serialize SQLAlchemy write transactions through one owned worker thread."""

    def __init__(
        self,
        session_factory: Callable[[], SessionT],
        *,
        max_queue_size: int = 256,
        result_timeout: float | None = 10.0,
        retry_policy: RetryPolicy | None = None,
        thread_name: str = "sqlite-write-queue",
        autostart: bool = True,
    ) -> None:
        if max_queue_size <= 0:
            raise ValueError("max_queue_size must be greater than zero")
        if result_timeout is not None and result_timeout <= 0:
            raise ValueError("result_timeout must be greater than zero or None")
        self._session_factory = session_factory
        self._queue: queue.Queue[object] = queue.Queue(maxsize=max_queue_size)
        self._result_timeout = result_timeout
        self._retry_policy = retry_policy or RetryPolicy()
        self._thread_name = thread_name
        self._autostart = autostart
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._state = "new"

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return self._state == "running" and thread is not None and thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if self._state == "running":
                return
            if self._state != "new":
                raise WriteQueueClosed("the SQLite writer cannot be restarted after shutdown")
            self._state = "running"
            self._thread = threading.Thread(target=self._run, name=self._thread_name, daemon=True)
            self._thread.start()

    def submit(
        self,
        operation: Callable[[SessionT], ResultT],
        *,
        enqueue_timeout: float | None = 0,
    ) -> Future[ResultT]:
        if not callable(operation):
            raise TypeError("operation must be callable")
        with self._lock:
            if self._state == "new" and self._autostart:
                self.start()
            if self._state != "running":
                raise WriteQueueClosed("the SQLite writer is not accepting work")
            future: Future[ResultT] = Future()
            item = _WorkItem(operation=operation, future=future)
            try:
                if enqueue_timeout is None:
                    self._queue.put(item)
                elif enqueue_timeout <= 0:
                    self._queue.put_nowait(item)
                else:
                    self._queue.put(item, timeout=enqueue_timeout)
            except queue.Full as exc:
                raise WriteQueueFull("the SQLite write queue is full") from exc
            return future

    def execute(
        self,
        operation: Callable[[SessionT], ResultT],
        *,
        enqueue_timeout: float | None = 0,
        result_timeout: float | None = None,
    ) -> ResultT:
        future = self.submit(operation, enqueue_timeout=enqueue_timeout)
        timeout = self._result_timeout if result_timeout is None else result_timeout
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError as exc:
            raise WriteResultTimeout(
                "timed out waiting for an accepted SQLite write; the operation may still complete"
            ) from exc

    async def execute_async(
        self,
        operation: Callable[[SessionT], ResultT],
        *,
        enqueue_timeout: float | None = 0,
        result_timeout: float | None = None,
    ) -> ResultT:
        future = self.submit(operation, enqueue_timeout=enqueue_timeout)
        timeout = self._result_timeout if result_timeout is None else result_timeout
        wrapped = asyncio.wrap_future(future)
        try:
            if timeout is None:
                return await wrapped
            return await asyncio.wait_for(asyncio.shield(wrapped), timeout=timeout)
        except TimeoutError as exc:
            raise WriteResultTimeout(
                "timed out waiting for an accepted SQLite write; the operation may still complete"
            ) from exc

    def close(self, *, timeout: float | None = 10.0) -> None:
        with self._lock:
            if self._state == "closed":
                return
            if self._state == "new":
                self._state = "closed"
                return
            if self._state == "running":
                self._state = "closing"
                self._queue.put(_STOP)
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
            if thread.is_alive():
                raise WriteResultTimeout("timed out while draining the SQLite write queue")
        with self._lock:
            self._state = "closed"

    def __enter__(self) -> SqliteWriteQueue[SessionT]:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is _STOP:
                    return
                self._execute_item(cast(_WorkItem[SessionT, Any], item))
            finally:
                self._queue.task_done()

    def _execute_item(self, item: _WorkItem[SessionT, ResultT]) -> None:
        delays: Iterator[float | None] = iter((*self._retry_policy.delays, None))
        for delay_after_failure in delays:
            session = self._session_factory()
            try:
                result = item.operation(session)
                session.commit()
            except Exception as exc:
                try:
                    session.rollback()
                except Exception:
                    logger.exception("failed to roll back a queued SQLite write")
                if delay_after_failure is not None and self._retry_policy.should_retry(exc):
                    time.sleep(delay_after_failure)
                    continue
                if not item.future.done():
                    item.future.set_exception(exc)
                return
            finally:
                try:
                    session.close()
                except Exception:
                    logger.exception("failed to close a queued SQLite session")
            if not item.future.done():
                item.future.set_result(result)
            return


@asynccontextmanager
async def writer_lifespan(writer: SqliteWriteQueue[Any]):
    """Start a writer for an ASGI lifespan and drain it without blocking the event loop."""

    writer.start()
    try:
        yield writer
    finally:
        await asyncio.to_thread(writer.close)

