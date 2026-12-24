import asyncio
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.browser import diagnostics, sessions
from app.services.browser.tools import run_browser_tool
from app.services.tooling.core.search import search


def test_safe_projection_and_limits():
    now = time.time()
    row = {
        "url": "https://user:secret@demo.test/secret/app.js?secret#secret",
        "source": "exception",
        "text": "TypeError: secret",
        "line": 4,
        "timestamp": now - 1,
    }
    net = {
        "url": row["url"],
        "method": "GET",
        "status": 403,
        "duration_ms": 3234,
        "resource_type": "XHR",
        "started_at": now - 3,
        "error_text": "secret",
        "trace_id": "secret",
        "response_body_excerpt": "secret",
    }

    def snapshot(*, since, clear):
        assert not clear and now - 61 < since < now - 59
        return SimpleNamespace(
            console_errors=[row, dict(row, url="file:///secret")],
            console_warnings=[dict(row, timestamp=now - 4, url=""), dict(row, url="https://other.test")],
            failed_requests=[net],
            slow_requests=[dict(net, status=200), dict(net, status=200, duration_ms=4000)],
        )

    session = SimpleNamespace(_internal=SimpleNamespace(debug=SimpleNamespace(snapshot=snapshot)))

    def read(name):
        result = diagnostics.report(session, name, lambda url: "demo.test" in url, limit=1, seconds=60)
        assert "secret" not in json.dumps(result)
        return result

    console = read(diagnostics.CONSOLE)
    assert console["total"] == 2 and console["truncated"]
    assert console["items"][0]["category"] == "TypeError"
    failed = read(diagnostics.FAILED)["items"][0]
    assert failed["resource"] == console["items"][0]["resource"]
    assert failed["status"] == 403
    assert read(diagnostics.SLOW)["items"][0]["duration_ms"] == 4000


def test_reject_invalid_parameters_and_missing_collector():
    for args in (
        {"limit": True},
        {"limit": 51},
        {"seconds": 601},
        {"seconds": 0},
        {"clear": True},
        {"profile": "other"},
    ):
        with pytest.raises(AppError):
            diagnostics.options(args)
    with pytest.raises(AppError) as error:
        diagnostics.report(object(), diagnostics.CONSOLE, lambda url: True, limit=10, seconds=30)
    assert error.value.status_code == 503
    catalog = [{"function": {"name": name}} for name in diagnostics.DESCRIPTIONS]
    for i, query in enumerate(("控制台报错", "资源加载失败", "加载太慢")):
        assert search(catalog, query, limit=1) == ([catalog[i]], True)


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"<script>console.error('TypeError: secret');"
                b"fetch('/slow');fetch('/missing?token=secret');</script>"
            )
        elif self.path == "/slow":
            time.sleep(3.2)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"done")
        else:
            self.send_error(404)

    def log_message(self, *args):
        pass


@pytest.mark.skipif(not os.environ.get("BROWSER_E2E"), reason="requires Chrome")
def test_real_chrome_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "browser_enabled", True)
    monkeypatch.setattr(settings, "browser_profiles_dir", str(tmp_path / "profiles"))
    monkeypatch.setattr(settings, "browser_headless", True)
    monkeypatch.setattr(settings, "browser_allowed_hosts", "127.0.0.1")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    async def scenario():
        try:
            nav = await run_browser_tool(
                "browser.navigate", {"url": f"http://127.0.0.1:{server.server_port}/"}, agent_id="diagnostic"
            )
            assert nav["success"], nav
            await asyncio.sleep(3.5)

            async def read(name):
                data = await run_browser_tool(name, {}, agent_id="diagnostic")
                assert "secret" not in json.dumps(data)
                return data["content"]["items"]

            assert any(r["category"] == "TypeError" for r in await read(diagnostics.CONSOLE))
            assert any(r["status"] == 404 for r in await read(diagnostics.FAILED))
            assert any(r["duration_ms"] >= 3000 for r in await read(diagnostics.SLOW))
        finally:
            await sessions.close_all()

    try:
        asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()
