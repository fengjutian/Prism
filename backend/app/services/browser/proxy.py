"""Start a dedicated proxied Chrome without changing global launcher state."""

import asyncio
import re
import subprocess
from functools import partial
from importlib import import_module
from typing import Any
from urllib.parse import urlsplit

_load_launcher = partial(import_module, "octop_browser.cdp.launcher")


def proxy_url(server: str) -> str:
    if (
        not re.fullmatch(r"(?:https?|socks5)://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\]):[0-9]+", server)
        or not urlsplit(server).port
    ):
        raise ValueError("Invalid BROWSER_PROXY_SERVER")
    return server


async def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            await asyncio.to_thread(proc.wait, timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            await asyncio.to_thread(proc.wait)


class ProxySession:
    def __init__(self, session: Any, proc: subprocess.Popen[bytes]):
        self.session = session
        self.proc = proc

    def __getattr__(self, name: str) -> Any:
        return getattr(self.session, name)

    async def close(self, *, kill: bool = True) -> None:
        try:
            await self.session.close(kill=False)
        finally:
            await _stop(self.proc)


async def create_proxied(factory: Any, profile: str, cfg: Any, manager: Any, server: str) -> ProxySession:
    server = proxy_url(server)
    if cfg.cdp_ws_url or cfg.cdp_host not in ("localhost", "127.0.0.1"):
        raise ValueError("BROWSER_PROXY_SERVER requires local Chrome")
    launcher = _load_launcher()
    chrome = cfg.chrome_bin or launcher.find_chrome()
    if not chrome:
        raise RuntimeError("Chrome unavailable")
    p = manager.get_or_create(profile)
    marker = p.data_dir / "DevToolsActivePort"
    before = marker.stat().st_mtime_ns if marker.exists() else None
    flags = launcher._build_flags(p, headless=cfg.browser_mode == "headless")
    flags = [x for x in flags if not x.startswith("--remote-debugging-port=")]
    proc = subprocess.Popen(
        [
            chrome,
            *flags,
            "--remote-debugging-port=0",
            "--enable-automation",
            f"--proxy-server={server}",
            "--disable-quic",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(15):
            while True:
                if proc.poll() is not None:
                    raise RuntimeError("Proxied Chrome exited")
                if marker.exists() and marker.stat().st_mtime_ns != before:
                    lines = marker.read_text().splitlines()
                    if len(lines) >= 2:
                        break
                await asyncio.sleep(0.05)
            port = int(lines[0])
            cfg.cdp_ws_url = await launcher.get_page_ws_url(port)
            session = await factory.create(profile=profile, settings=cfg, profile_manager=manager)
            session._internal._profile.cdp_port = port
            args = await session._internal.client.send("Browser.getBrowserCommandLine", {})
            if f"--proxy-server={server}" not in args["arguments"]:
                raise RuntimeError("Proxy not applied")
            return ProxySession(session, proc)
    except BaseException:
        await _stop(proc)
        raise
