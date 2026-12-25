import asyncio
import io
import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import jsonschema
import pytest
from PIL import Image

from app.core.errors import AppError
from app.services.browser import page_audit
from app.services.git import inspect_refs
from app.services.git.target import GitTarget
from app.services.tooling import developer_catalog as d
from app.services.tooling import developer_local, window_scope
from app.services.tooling.office import local_catalog, local_files
from app.services.tooling.workspace import sqlite_tools

try:
    from playwright.async_api import async_playwright
except ImportError:
    async_playwright = None


def test_totals():
    names = [*d.BROWSER, *d.GIT, *d.SQL, *d.WINDOWS, *d.LOCAL]
    assert len(names) == len(set(names)) == 169
    assert d.LOCAL.keys() <= local_catalog.TOOLS.keys()
    assert not d.WINDOWS.keys() & local_catalog.TOOLS.keys()


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    if not shutil.which("git"):
        pytest.skip("git")
    path = tmp_path_factory.mktemp("history")

    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=Tester", "-c", "user.email=test@example.invalid", *args],
            cwd=path,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull},
            capture_output=True,
            check=True,
            text=True,
        ).stdout.strip()

    git("init", "-b", "main")
    (path / "a.txt").write_text("test")
    git("add", "a.txt")
    git("commit", "-m", "first")
    base = git("rev-parse", "HEAD")
    git("mv", "a.txt", "b.txt")
    git("commit", "-m", "second")
    git("tag", "v1")
    return GitTarget(path), base


@pytest.mark.parametrize("name", d.GIT)
def test_history(name, project):
    target, base = project
    args = {
        "repo": target.root.name,
        **{k: {"base": base, "revision": "HEAD", "path": "b.txt"}[k] for k in d.GIT[name][1].split()},
    }
    jsonschema.validate(args, inspect_refs.schema(name))
    result = inspect_refs.inspect(target, name, args)
    if name == "git.divergence":
        assert result == {"base_only": 0, "revision_only": 1}
    elif name not in ("git.merges", "git.directory_stats"):
        assert result["items"], name


@pytest.mark.parametrize("name", d.SQL)
def test_sql(name):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(
            "create table demo(id integer primary key, val int, title text); "
            "insert into demo(val,title) values(3,'A'),(4,'B'),(3,'A'); pragma query_only=on;"
        )
        values = {"path": "x.db", "table": "demo", "field": "val", "measure": "val", "needle": "A"}
        if name in ("database.lengths", "database.blank", "database.search"):
            values["field"] = "title"
        schema = sqlite_tools.schema(name)
        args = {k: values[k] for k in schema["required"]}
        jsonschema.validate(args, schema)
        result = sqlite_tools._inspect(db, name, args)
        assert result
        if name == "database.numeric":
            assert result["rows"][0][-1] == 10
        if name == "database.search":
            assert len(result["rows"]) == 2


@pytest.mark.parametrize("name", d.LOCAL)
def test_local(name, monkeypatch):
    kind, op = name.split(".")
    values = {
        "path": "a.py",
        "paths": ["a.py", "b.py"],
        "lines": 2,
        "needle": "Error",
        "module": "b",
        "rects": [[0, 0, 10, 10], [5, 5, 10, 10]],
        "dpi": 144,
        "x": 1,
        "y": 1,
        "x2": 2,
        "y2": 2,
        "color": "#ffffff",
        "tolerance": 1,
    }
    _, fields, read = d.LOCAL[name]
    args = {k: values[k] for k in fields.split()}
    props = {k: local_catalog.FIELDS[k] for k in args}
    d.constrain(name, props)
    jsonschema.validate(args, local_catalog._object(props))
    data = b"import b\n# TODO: sample\ndef test_x():\n    assert True\n    return 1\n"
    if kind == "api":
        doc = {
            "openapi": "3.1.0",
            "paths": {
                "/x": {"get": {"responses": {"200": {"content": {"application/json": {"example": {"id": 1}}}}}}}
            },
        }
        data = json.dumps(doc).encode()
        if op == "validate":
            data = b'{"type":"object","required":["name"]}'
    if kind == "shell":
        data = b"2026-01-01 13:45 Error 123\nError 124\nKEY=abc\n"
        if op.startswith("npm") or op == "lock_versions":
            data = b'{"packages":{},"engines":{"node":"20"}}'
        if op in ("coverage_report", "junit"):
            data = b"<suite><testcase name='A' time='1'><failure/></testcase><class line-rate='0.5'/></suite>"
        if op in ("python_project", "cargo_manifest"):
            data = b'[project]\nname="a"'
    if op in ("toml_check",):
        data = b"x=1"
    if op == "json_format":
        data = b'{"value":1}'
    if kind == "desktop":
        data = b'[{"id":1,"role":"button","tab":0}]'
        if op in ("changed_region", "sample_color", "contrast", "locate_color"):
            buf = io.BytesIO()
            Image.new("RGB", (16, 16), "white").save(buf, "PNG")
            data = buf.getvalue()

    def read_file(path, grant_key):
        assert grant_key == "scope"
        if name == "api.validate" and path == "b.py":
            return b"{}"
        return data

    monkeypatch.setattr(developer_local, "read_local_bytes", read_file)
    result = local_files.process(name, args, "scope")
    if read:
        assert isinstance(result, dict) and result
    else:
        assert result[0] in ("md", "json") and result[1]
    if name == "api.validate":
        assert not result["valid"]
    if name == "desktop.overlap":
        assert result["overlap"] == 25
    if name == "code.impact":
        assert result["upstream"] == ["a"]


@pytest.mark.parametrize("name", d.WINDOWS)
def test_bound_windows(name, monkeypatch):
    binding = "agent:42:22000:7"
    monkeypatch.delenv("PRISM_BOUND_WINDOW", raising=False)
    assert not window_scope.enabled("agent")
    monkeypatch.setenv("PRISM_BOUND_WINDOW", binding)
    gui = Mock()
    gui.GetAncestor.return_value = 7
    gui.GetWindowRect.return_value = (50, 50, 300, 400)
    gui.GetForegroundWindow.return_value = 7
    gui.GetClassName.return_value = "Button"
    gui.EnumChildWindows.side_effect = lambda h, callback, context: callback(8, None)
    monkeypatch.setattr(window_scope, "win32gui", gui)
    proc = Mock()
    proc.GetWindowThreadProcessId.return_value = (1, 42)
    monkeypatch.setattr(window_scope, "win32process", proc)
    api = Mock()
    api.GetMonitorInfo.return_value = {"Work": [0, 0, 1000, 700], "Monitor": [0, 0, 1000, 800]}
    monkeypatch.setattr(window_scope, "win32api", api)
    monkeypatch.setattr(window_scope, "ctypes", Mock())
    ps = Mock()
    ps.Process.return_value.create_time.return_value = 22
    monkeypatch.setattr(window_scope, "psutil", ps)
    assert not window_scope.enabled("other")
    with pytest.raises(AppError):
        window_scope.execute("agent", name, {"binding": "old"})
    values = {"class_name": "Button", "x": 32, "y": 32, "width": 200, "height": 160, "side": "right"}
    args = {"binding": binding, **{k: values[k] for k in d.WINDOWS[name][1].split()}}
    assert window_scope.execute("agent", name, args)
    ps.Process.return_value.create_time.return_value = 23
    assert not window_scope.enabled("agent")


def test_browser():
    if not async_playwright:
        pytest.skip("Playwright unavailable")
    asyncio.run(_browser())


async def _browser():
    async with async_playwright() as p:
        if not Path(p.chromium.executable_path).exists():
            pytest.skip("No Chromium installation")
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.route(
                "**/*",
                lambda route: route.fulfill(
                    content_type="text/html",
                    body="""<style>@media(min-width: 360px){main{display:grid}}</style>
                    <main><h1>Title</h1><h3>Skip</h3><form><input value="PRIVATE">
                    <button>Save</button></form><a href="#unknown">Link</a>
                    <img><table><tr><th>Header</th></tr></table></main>""",
                ),
            )
            await page.goto("https://example.test/demo")
            client = await page.context.new_cdp_session(page)
            tabs = SimpleNamespace(metadata={"tabs": [{"url": "https://example.test/?PRIVATE", "active": True}]})
            session = SimpleNamespace(
                _internal=SimpleNamespace(client=client), list_tabs=AsyncMock(return_value=tabs)
            )
            for name in d.BROWSER:
                result = await page_audit.report(session, name)
                assert "PRIVATE" not in json.dumps(result)
                if name == "browser.headings":
                    assert result["items"][1]["skip"]
                if name == "browser.web_grids":
                    assert result["items"]
        finally:
            await browser.close()
