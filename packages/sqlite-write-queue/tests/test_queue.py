from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

import pytest
from sqlalchemy import Integer, create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from sqlite_write_queue import (
    RetryPolicy,
    SqliteWriteQueue,
    WriteQueueClosed,
    WriteQueueFull,
    writer_lifespan,
)


class Base(DeclarativeBase):
    pass


class Counter(Base):
    __tablename__ = "counters"

    id: Mapped[int] = mapped_column(primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


@pytest.fixture
def sessions(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'queue.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(Counter(id=1, value=0))
        db.commit()
    yield factory
    engine.dispose()


def test_concurrent_producers_are_serialized(sessions) -> None:
    writer = SqliteWriteQueue(sessions, max_queue_size=64)
    barrier = threading.Barrier(12)
    failures: list[BaseException] = []

    def producer() -> None:
        try:
            barrier.wait()

            def increment(db: Session) -> int:
                counter = db.get(Counter, 1)
                assert counter is not None
                counter.value += 1
                return counter.value

            writer.execute(increment, enqueue_timeout=2)
        except BaseException as exc:  # pragma: no cover - reported by the assertion below
            failures.append(exc)

    threads = [threading.Thread(target=producer) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    writer.close()

    assert failures == []
    with sessions() as db:
        assert db.scalar(select(Counter.value).where(Counter.id == 1)) == 12


def test_failed_operation_rolls_back_and_worker_continues(sessions) -> None:
    writer = SqliteWriteQueue(sessions)

    def fail(db: Session) -> None:
        counter = db.get(Counter, 1)
        assert counter is not None
        counter.value = 99
        raise ValueError("no commit")

    with pytest.raises(ValueError, match="no commit"):
        writer.execute(fail)

    writer.execute(lambda db: setattr(db.get(Counter, 1), "value", 7))
    writer.close()
    with sessions() as db:
        assert db.scalar(select(Counter.value).where(Counter.id == 1)) == 7


def test_locked_commit_is_retried() -> None:
    commits = 0
    rollbacks = 0
    closes = 0

    class FakeSession:
        def commit(self) -> None:
            nonlocal commits
            commits += 1
            if commits == 1:
                raise OperationalError("commit", {}, sqlite3.OperationalError("database is locked"))

        def rollback(self) -> None:
            nonlocal rollbacks
            rollbacks += 1

        def close(self) -> None:
            nonlocal closes
            closes += 1

    writer = SqliteWriteQueue(
        FakeSession,
        retry_policy=RetryPolicy(delays=(0,)),
    )
    assert writer.execute(lambda _db: "ok") == "ok"
    writer.close()
    assert (commits, rollbacks, closes) == (2, 1, 2)


def test_bounded_queue_rejects_excess_work(sessions) -> None:
    entered = threading.Event()
    release = threading.Event()
    writer = SqliteWriteQueue(sessions, max_queue_size=1)

    def block(_db: Session) -> None:
        entered.set()
        release.wait(timeout=2)

    first = writer.submit(block)
    assert entered.wait(timeout=1)
    second = writer.submit(lambda _db: None)
    with pytest.raises(WriteQueueFull):
        writer.submit(lambda _db: None)
    release.set()
    first.result(timeout=1)
    second.result(timeout=1)
    writer.close()


def test_shutdown_rejects_new_work(sessions) -> None:
    writer = SqliteWriteQueue(sessions)
    writer.start()
    writer.close()
    with pytest.raises(WriteQueueClosed):
        writer.submit(lambda _db: None)


def test_async_api_and_lifespan(sessions) -> None:
    async def scenario() -> None:
        writer = SqliteWriteQueue(sessions, autostart=False)
        async with writer_lifespan(writer):
            result = await writer.execute_async(lambda _db: 42)
            assert result == 42
            assert writer.is_running
        assert not writer.is_running

    asyncio.run(scenario())

