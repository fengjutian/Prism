"""Per-agent, single desktop process preview leases backed by prism-shell."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
from uuid import uuid4

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace import desktop_shell

_lock = threading.RLock()
_leases: dict[str, tuple[str, socket.socket, threading.Timer]] = {}
_services: dict[str, Service] = {}
_HOST = "127.0.0.1"


def _expire(owner: str, listener: socket.socket) -> None:
    with _lock:
        lease = _leases.get(owner)
        if lease and lease[1] is listener:
            _leases.pop(owner)
            listener.close()


def allocate(owner: str, grant: str) -> dict:
    with _lock:
        old = _leases.pop(owner, None)
        if old:
            old[2].cancel()
            old[1].close()
        listener = socket.socket()
        try:
            listener.bind((_HOST, 0))
            port = listener.getsockname()[1]
        except OSError as exc:
            listener.close()
            raise desktop_shell.unavailable() from exc
        timer = threading.Timer(180, _expire, (owner, listener))
        _leases[owner] = (grant, listener, timer)
        timer.daemon = True
        timer.start()
        return {"host": _HOST, "port": port, "expires_in_seconds": 180}


def check_port(owner: str, grant: str, port: int) -> None:
    with _lock:
        lease = _leases.get(owner)
        if not lease or lease[0] != grant or lease[1].getsockname()[1] != port:
            raise AppError(
                ErrorCode.TOOL_ARGUMENTS_INVALID,
                "请重新调用 shell.port.allocate 获取当前项目端口。",
                status_code=422,
            )


class Service:
    def __init__(self, grant: str, port: int, snapshot: dict):
        self.grant = grant
        self.port = port
        self.id = uuid4().hex
        self.buffer = bytearray()
        self.mutex = threading.Lock()
        request = {key: snapshot[key] for key in ("mode", "cwd", "command")}
        request["timeout_ms"] = 600000
        try:
            self.process = subprocess.Popen(
                [str(desktop_shell.binary_path())],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=desktop_shell.environment(),
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as exc:
            raise desktop_shell.unavailable() from exc
        assert self.process.stdin
        try:
            self.process.stdin.write((json.dumps(request) + "\n").encode())
            self.process.stdin.flush()
            threading.Thread(target=self._read, daemon=True).start()
        except (OSError, RuntimeError) as exc:
            self.stop()
            raise desktop_shell.unavailable() from exc

    def _read(self):
        assert self.process.stdout
        with self.process.stdout as pipe:
            while chunk := pipe.read1(4096):
                with self.mutex:
                    self.buffer.extend(chunk)
                    del self.buffer[:-32768]
        self.process.wait()

    def ready(self):
        if self.process.poll() is not None:
            return False
        with socket.socket() as sock:
            sock.settimeout(0.1)
            return sock.connect_ex((_HOST, self.port)) == 0

    def status(self):
        ready = self.ready()
        code = self.process.poll()
        return {
            "service_id": self.id,
            "port": self.port,
            "running": code is None,
            "ready": ready and code is None,
            "exit_code": code,
            "url": f"http://{_HOST}:{self.port}/" if ready and code is None else None,
        }

    def stop(self):
        assert self.process.stdin
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired as exc:
            raise AppError(ErrorCode.TOOL_TIMEOUT, "桌面命令超时或执行器连接中断", status_code=504) from exc


def manage(owner: str, grant: str, name: str, args: dict, snapshot: dict | None) -> dict:
    with _lock:
        service = _services.get(owner)
        if name == "shell.dev.start":
            if service and service.process.poll() is None:
                raise AppError(
                    ErrorCode.TOOL_EXECUTION_FAILED, "当前 Agent 已有开发服务运行，请先停止。", status_code=409
                )
            check_port(owner, grant, args["port"])
            _, listener, timer = _leases.pop(owner)
            timer.cancel()
            listener.close()
            assert snapshot is not None
            service = Service(grant, args["port"], snapshot)
            _services[owner] = service
        elif not service or service.grant != grant:
            if name == "shell.dev.status":
                return {"running": False, "ready": False}
            raise desktop_shell.changed()
    if name == "shell.dev.logs":
        with service.mutex:
            return {"service_id": service.id, "output": service.buffer.decode("utf-8", errors="replace")}
    if name == "shell.dev.stop":
        if args["service_id"] != service.id:
            raise desktop_shell.changed()
        service.stop()
    if name == "shell.dev.start":
        deadline = time.monotonic() + 4
        while service.process.poll() is None and time.monotonic() < deadline and not service.ready():
            time.sleep(0.1)
    return service.status()
