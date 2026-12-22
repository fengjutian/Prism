import sqlite3

import httpx
import pytest

from app.services.knowledge_base.enterprise_pull import import_rows, read_feed, read_view
from app.services.knowledge_base.managed_index import ManagedIndex


def test_enterprise_pull(tmp_path, monkeypatch):
    path = tmp_path / "export.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE knowledge_export(id TEXT,content TEXT,readers TEXT)")
    db.execute("INSERT INTO knowledge_export VALUES(?,?,?)", ("policy", "travel", '["role:admin"]'))
    db.commit()
    db.close()
    records = read_view(f"sqlite:///{path}")
    store = ManagedIndex(tmp_path / "test.db", "t", "b")
    try:
        import_rows(store, "hr", records)
        import_rows(store, "hr", records)
        assert store.db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 1
        with pytest.raises(ValueError):
            import_rows(
                store, "hr", [{**records[0], "content": "edit"}, {"id": "x", "content": "x", "readers": ["admin"]}]
            )
        assert store.db.execute("SELECT content FROM current_docs").fetchone()[0] == "travel"
        with pytest.raises(ValueError):
            read_feed("http://example.org", "")

        def handler(request):
            assert request.headers["Authorization"] == "Bearer example"
            return httpx.Response(200, json=records)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            monkeypatch.setattr(httpx, "stream", client.stream)
            assert read_feed("https://example.org", "example") == records
    finally:
        store.db.close()
