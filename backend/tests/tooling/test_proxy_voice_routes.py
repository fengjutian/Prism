import asyncio
import os

import httpx
import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services import voice
from app.services.browser import sessions
from app.services.browser.proxy import proxy_url


@pytest.mark.parametrize("status", [401, 429, 503])
@pytest.mark.parametrize("kind", ["stt", "tts"])
def test_routes(monkeypatch, status, kind):
    for prefix in ("", "backup_"):
        name = prefix.strip("_") or "main"
        for key, value in {"base_url": f"https://{name}.example", "api_key": name, "model": name}.items():
            monkeypatch.setattr(settings, f"voice_{kind}_{prefix}{key}", value)
    monkeypatch.setattr(settings, f"voice_{kind}_route", "auto")
    hosts = []

    def respond(request):
        host = request.url.host.split(".")[0]
        hosts.append(host)
        assert request.headers["Authorization"] == "Bearer " + host
        assert host.encode() in request.content
        if host == "main":
            return httpx.Response(status)
        return httpx.Response(200, json={"text": "ok"}) if kind == "stt" else httpx.Response(200, content=b"ok")

    transport = httpx.MockTransport(respond)

    def run():
        return (
            voice.transcribe(b"test", transport=transport)
            if kind == "stt"
            else voice.synthesize("test", transport=transport)[0]
        )

    if status == 401:
        with pytest.raises(AppError):
            run()
        assert hosts == ["main"]
    else:
        assert run() in ("ok", b"ok")
        assert hosts == ["main", "backup"]


def test_proxy_validation():
    for url in ("http://user:key@host:90", "http://host:99,direct://", "http://host:99999"):
        with pytest.raises(ValueError):
            proxy_url(url)


@pytest.mark.skipif(not os.getenv("BROWSER_E2E"), reason="Chrome required")
def test_proxy_traffic(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "browser_profiles_dir", str(tmp_path))

    async def run():
        seen = asyncio.Event()

        async def accept(reader, writer):
            line = await reader.readline()
            if line.startswith(b"GET http://proxy-test.invalid/"):
                seen.set()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            await writer.drain()
            writer.close()

        async with await asyncio.start_server(accept, "127.0.0.1", 0) as server:
            monkeypatch.setattr(
                settings, "browser_proxy_server", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            )
            session = await sessions._create("test-proxy")
            try:
                assert await sessions._alive(session)
                await session._internal.client.send("Page.navigate", {"url": "http://proxy-test.invalid/"})
                await asyncio.wait_for(seen.wait(), 5)
            finally:
                await session.close()
            assert session.proc.poll() is not None

    asyncio.run(run())
