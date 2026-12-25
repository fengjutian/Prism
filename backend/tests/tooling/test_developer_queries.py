import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent
from app.services.agents.run_tools import available_tool_specs
from app.services.git import inspect_refs
from app.services.tooling.builtin.git import ensure_git_tools, run_git_tool
from app.services.tooling.workspace import managed, project_shell, sqlite_tools
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.fixture
def root(tmp_path, monkeypatch, agent):
    base = tmp_path / "sample"
    base.mkdir()
    config = tmp_path / "grant.txt"
    config.write_text(str(base), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    monkeypatch.setattr(settings, "git_repository_roots", str(base))
    with SessionLocal() as db:
        project_shell.register(db)
        ensure_git_tools(db)
        row = db.get(Agent, agent["id"])
        row.local_directory_access = "read"
        row.local_directory_grant_key = local_directory_grant_key(row.id)
        row.directory_guard_enabled = True
        db.commit()
    return base


def invoke(client, agent, name, **args):
    url = f"/api/v1/agents/{agent['id']}/tools/{name}/invoke"
    response = client.post(url, json={"arguments": args})
    assert response.status_code == 200, response.text
    return response.json()


def allow(client, agent, names):
    url = f"/api/v1/agents/{agent['id']}/tool-access"
    reply = client.put(url, json={"effect": "allow", "tools": list(names)})
    assert set(reply.json()) == set(names), reply.text
    with SessionLocal() as db:
        specs = available_tool_specs(db, agent=db.get(Agent, agent["id"]))
        assert set(names) <= {spec["function"]["name"] for spec in specs}


def test_sqlite_read_only_gateway(client, agent, root):
    path = root / "demo.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE orders(id INTEGER PRIMARY KEY, status TEXT, data BLOB,
                FOREIGN KEY(id) REFERENCES orders(id) ON DELETE CASCADE);
            CREATE INDEX state_idx ON orders(status);
            CREATE VIEW hidden AS SELECT * FROM orders;
            INSERT INTO orders VALUES (1,'open',x'0102'),(2,'open',NULL),(3,NULL,NULL);
        """)
    original = path.read_bytes()

    def run(action, **args):
        return invoke(client, agent, "database." + action, path="demo.db", **args)

    assert not run("tables")["allowed"]
    assert not run("count", table="orders")["allowed"]
    assert not run("storage")["allowed"]
    assert not run("quick_check")["allowed"]
    allow(client, agent, sqlite_tools.TOOLS)
    storage = run("storage")["result"]
    assert storage["total_bytes"] == len(original) == storage["page_count"] * storage["page_size"]
    assert storage["free_bytes"] == storage["free_pages"] * storage["page_size"]
    assert run("quick_check")["result"] == {"ok": True}
    assert not run("quick_check", sql="DELETE FROM orders")["allowed"]
    assert run("count", table="orders")["result"] == {"count": 3}
    assert run("count", table="hidden")["status"] != "succeeded"
    fk = run("foreign_keys", table="orders")["result"]["foreign_keys"][0]
    assert (fk["column"], fk["target_table"], fk["on_delete"]) == ("id", "orders", "CASCADE")
    assert run("tables")["result"]["tables"] == ["orders"]
    assert run("schema", table="orders")["result"]["columns"][0]["primary_key"] == 1
    assert run("indexes", table="orders")["result"]["indexes"][0]["columns"] == ["status"]
    request = {"table": "orders", "columns": ["id", "data"], "where": {"status": "open"}, "limit": 1}
    result = run("query", **request)["result"]
    assert result["truncated"] and result["rows"] == [[1, {"blob_bytes": 2}]]
    assert run("explain", **request)["result"]["plan"]
    assert run("query", table="orders", columns=["id"], where={"status": None})["result"]["rows"] == [[3]]
    assert run("query", table="orders", columns=["id"], where={"status": "' OR 1=1 --"})["result"]["rows"] == []
    for invalid in (
        {"sql": "DELETE FROM orders"},
        {"table": "hidden"},
        {"columns": ["bad"]},
        {"limit": 101},
        {"table": "orders; DROP TABLE orders"},
    ):
        assert run("query", **(request | invalid))["status"] != "succeeded"
    assert path.read_bytes() == original
    for name in sqlite_tools.TOOLS:
        assert not managed.workspace_tools(name, SimpleNamespace(), SimpleNamespace(), SimpleNamespace())
    (root.parent / "external.db").write_bytes(original)
    os.link(root.parent / "external.db", root / "linked.db")
    (root / "wal.db").write_bytes(original[:18] + b"\x02\x02" + original[20:])
    for bad in ("../external.db", "linked.db", "wal.db"):
        assert invoke(client, agent, "database.tables", path=bad)["status"] != "succeeded"


@pytest.mark.skipif(not shutil.which("git"), reason="requires git")
def test_git_inventory(client, agent, root, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=root,
            check=True,
            capture_output=True,
        )

    git("init", "-b", "main")
    (root / "demo file.txt").write_text("demo")
    git("add", "--", "demo file.txt")
    git("commit", "-m", "fixture")
    git("branch", "topic")
    git("tag", "v1")
    allow(client, agent, inspect_refs.TOOLS)

    def run(action, **args):
        return invoke(client, agent, "git." + action, repo=root.name, **args)

    branches = run("branches", limit=1)["result"]
    assert branches["truncated"] and branches["items"][0]["current"]
    assert run("tags")["result"]["items"][0]["name"] == "v1"
    for name in ("tracked_files", "changed_files"):
        assert run(name)["result"]["items"] == [{"path": "demo file.txt"}]
    assert not run("changed_files", revision="--all")["allowed"]
    git("switch", "topic")
    (root / "demo file.txt").write_text("topic")
    git("commit", "-am", "topic")
    git("switch", "main")
    (root / "demo file.txt").write_text("main")
    git("commit", "-am", "main")
    with pytest.raises(subprocess.CalledProcessError):
        git("merge", "topic")
    (root / "new.txt").write_text("new")
    git("add", "new.txt")
    assert run("conflicts")["result"]["items"] == [{"path": "demo file.txt"}]
    assert run("staged_files")["result"]["items"] == [{"path": "new.txt"}]
    (root / ".git/info/exclude").write_text("ignored.txt\n")
    (root / "ignored.txt").write_text("private")
    (root / "not tracked.txt").write_text("new")
    assert run("untracked_files")["result"]["items"] == [{"path": "not tracked.txt"}]
    (root / "new.txt").unlink()
    assert run("deleted_files")["result"]["items"] == [{"path": "new.txt"}]
    git("add", "-u", "--", "new.txt")
    assert run("deleted_files")["result"]["items"] == []
    with pytest.raises(AppError):
        run_git_tool("git.tags", {"repo": root.name}, directory_root=root / "outside", directory_access="read")
