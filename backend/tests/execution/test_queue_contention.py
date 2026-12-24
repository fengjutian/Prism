import asyncio

from sqlalchemy import event

from app.db.session import engine
from app.evals.queue import tick


def test_queue_contention(client):
    statements = []

    def capture(conn, cursor, statement, parameters, context, many):
        statements.append(statement.strip().split()[0].upper())

    with engine.connect() as writer:
        writer.exec_driver_sql("BEGIN IMMEDIATE")
        event.listen(engine, "before_cursor_execute", capture)
        try:
            asyncio.run(tick())
        finally:
            event.remove(engine, "before_cursor_execute", capture)
            writer.rollback()
    assert "SELECT" in statements
    assert not set(statements).intersection({"UPDATE", "INSERT", "DELETE"})
