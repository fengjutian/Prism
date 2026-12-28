import os
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent
from app.services.agents.tools.run_tools import available_tool_specs
from app.services.tooling.workspace import code_navigation as code
from app.services.tooling.workspace import managed
from app.services.tooling.workspace.directory_tree import ensure_local_directory_tree_tools
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "demo"
    root.mkdir()
    config = tmp_path / "directory.txt"
    config.write_text(str(root), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    (root / "app.py").write_text(
        "class Store:\n    def load(self): return 1\n    def run(self): return self.load()\n"
        "class Cache:\n    def load(self): return 2\n# load()\ntext = 'load()'\n",
        encoding="utf8",
    )
    (root / "ui.tsx").write_text(
        "export const Page = () => <main>{store.load()}</main>;\n// load()\n", encoding="utf8"
    )
    (root / "bad.ts").write_text("const broken = ;")
    (root / "util.js").write_text("export function load(x) { return x; }")
    (root / "main.ts").write_text("interface Options {key:string}; type Id = number;")
    return root


def query(tool, paths, **params):
    return code.navigate(tool, {"paths": paths, **params}, grant_key=local_directory_grant_key())


def test_scopes_comments_and_files(project):
    paths = ["app.py", "ui.tsx", "util.js", "main.ts"]
    symbols = query(code.SYMBOLS, paths)
    assert {"Page", "Store.run", "Cache.load", "Id", "Options"} <= {r["qualified_name"] for r in symbols["items"]}
    assert query(code.DEFINITION, paths, symbol="load")["total"] == 3
    qualified = query(code.DEFINITION, paths, symbol="Store.load")
    assert qualified["total"] == 1 and qualified["items"][0]["line"] == 2
    result = query(code.REFERENCES, paths, symbol="load")
    assert [(r["scope"], r["receiver"]) for r in result["items"]] == [("Store.run", "self"), ("Page", "store")]
    assert query(code.REFERENCES, paths, symbol="load", scope="Page")["total"] == 1
    checks = query(code.SYNTAX, [*paths, "bad.ts"])
    assert checks["syntax_error_files"] == ["bad.ts"] and checks["items"][0]["line"] == 1
    capped = query(code.SYMBOLS, paths, limit=1)
    assert capped["truncated"] and len(capped["items"]) == 1


def test_boundaries(project):
    outside = project.parent / "private.py"
    outside.write_text("def private(): pass")
    os.link(outside, project / "linked.py")
    (project / "big.py").write_bytes(b"x" * 131073)
    for bad in ("../private.py", str(outside), "linked.py", "big.py", "notes.txt"):
        with pytest.raises(AppError):
            query(code.SYMBOLS, ["app.py", bad])
    with pytest.raises(AppError):
        code.navigate(code.SYMBOLS, {"paths": ["app.py"]}, grant_key="expired")
    for name in code.DESCRIPTIONS:
        assert not managed.workspace_tools(name, SimpleNamespace(), SimpleNamespace(), SimpleNamespace())


def test_gateway_respects_directory_and_deny(client, agent, project):
    aid = agent["id"]
    with SessionLocal() as db:
        ensure_local_directory_tree_tools(db)
        row = db.get(Agent, aid)
        row.local_directory_access = "read"
        row.directory_guard_enabled = True
        row.local_directory_grant_key = local_directory_grant_key(aid)
        db.commit()
        specs = available_tool_specs(db, agent=row)
        assert set(code.DESCRIPTIONS) <= {s["function"]["name"] for s in specs}
    url = f"/api/v1/agents/{aid}"

    def invoke(paths):
        return client.post(url + "/tools/code.symbols/invoke", json={"arguments": {"paths": paths}}).json()

    assert invoke(["ui.tsx"])["result"]["items"][0]["name"] == "Page"
    assert not invoke([])["allowed"]
    assert not invoke(["ui.tsx"] * 33)["allowed"]
    assert client.put(url + "/tool-access", json={"tools": ["code.symbols"], "effect": "deny"}).json() == [
        "code.symbols"
    ]
    assert not invoke(["ui.tsx"])["allowed"]
