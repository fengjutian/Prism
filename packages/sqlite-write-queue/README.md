# OAOS SQLite Write Queue

A small, SQLAlchemy-native queue that funnels SQLite writes through one background thread. It is intended for
single-process desktop services that use SQLite in WAL mode and need predictable backpressure instead of competing
write transactions.

## What it guarantees

- One write transaction at a time per queue.
- A fresh SQLAlchemy `Session` for every operation.
- Automatic commit, rollback, and close.
- A bounded queue; overload is visible as `WriteQueueFull`.
- Limited retries for SQLite `database is locked` failures.
- Synchronous and asyncio callers, plus a lifespan helper.
- Graceful shutdown that drains accepted work.

It does not coordinate multiple processes. Run one application worker per SQLite database, or use PostgreSQL when
multiple processes must write concurrently.

## Usage

```python
from sqlite_write_queue import SqliteWriteQueue

writer = SqliteWriteQueue(SessionLocal, max_queue_size=256)
writer.start()

def update(session):
    row = session.get(MyModel, row_id)
    row.last_used_at = now
    return row.id  # Return plain/detached-safe data, not an attached ORM object.

row_id = writer.execute(update)
writer.close()
```

Async callers use the same worker:

```python
row_id = await writer.execute_async(update)
```

For an ASGI/FastAPI lifespan:

```python
from sqlite_write_queue import writer_lifespan

@asynccontextmanager
async def lifespan(app):
    async with writer_lifespan(writer):
        yield
```

Operations must contain only database work. Do not perform network calls, model inference, tool execution, or other
slow external work while the writer owns the transaction.

