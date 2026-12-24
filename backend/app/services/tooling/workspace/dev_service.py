"""Per-agent, single desktop process preview leases backed by prism-shell."""

from __future__ import annotations

import http.client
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
    def __init__(self, grant: str, port: int, snapshot: dict, *, timeout_ms: int = 600000):
        self.grant = grant
        self.port = port
        self.id = uuid4().hex
        self.buffer = bytearray()
        self.mutex = threading.Lock()
        self.drained = threading.Event()
        self.truncated = False
        self.cancelled = False
        request = {key: snapshot[key] for key in ("mode", "cwd", "command")}
        request["timeout_ms"] = timeout_ms
        try:
            self.process = subprocess.Popen(
                [str(desktop_shell.binary_path())],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=desktop_shell.environment(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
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
                    self.truncated |= len(self.buffer) > 32768
                    del self.buffer[:-32768]
        self.process.wait()
        self.drained.set()

    def output(self) -> dict:
        if self.process.poll() is not None:
            self.drained.wait(1)
        with self.mutex:
            return {"output": self.buffer.decode("utf-8", errors="replace"), "truncated": self.truncated}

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
        if self.process.poll() is not None:
            return
        self.cancelled = True
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired as exc:
            raise AppError(ErrorCode.TOOL_TIMEOUT, "桌面命令超时或执行器连接中断", status_code=504) from exc


def restart_port(owner: str, grant: str, service_id: str) -> int:
    with _lock:
        service = _services.get(owner)
        if not service or service.grant != grant or service.id != service_id:
            raise desktop_shell.changed()
        return service.port


def _health(service: Service) -> dict:
    result = {**service.status(), "healthy": False, "http_status": None}
    if not result["ready"]:
        return result
    connection = http.client.HTTPConnection(_HOST, service.port, timeout=2)
    start = time.monotonic()
    try:
        connection.request("GET", "/", headers={"Connection": "close"})
        with connection.getresponse() as response:
            result["http_status"] = response.status
            result["healthy"] = 200 <= response.status < 400 and service.process.poll() is None
    except (OSError, http.client.HTTPException):
        result["healthy"] = False
    finally:
        connection.close()
    result["latency_ms"] = round((time.monotonic() - start) * 1000)
    return result


def _diagnose(service: Service) -> dict:
    result = service.status()
    log = service.output()["output"].lower()
    patterns = {
        "port_in_use": ("eaddrinuse", "address already in use", "port is already in use"),
        "missing_dependency": ("cannot find module", "err_module_not_found", "cannot find package"),
        "missing_command": ("command not found", "is not recognized", "不是内部或外部命令"),
        "permission_denied": ("eacces", "permission denied", "eperm"),
        "syntax_error": ("syntaxerror", "syntax error"),
    }
    result["signals"] = [key for key, tokens in patterns.items() if any(token in log for token in tokens)]
    result["state"] = (
        "ready"
        if result["ready"]
        else "waiting_for_port"
        if result["running"]
        else "timeout"
        if result["exit_code"] == 124
        else "stopped"
        if service.cancelled
        else "exited"
    )
    return result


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
        elif name == "shell.dev.restart":
            if not snapshot or snapshot.get("service_id") != service.id or args["service_id"] != service.id:
                raise desktop_shell.changed()
            service.stop()
            service = Service(grant, service.port, snapshot)
            _services[owner] = service
    if name == "shell.dev.health":
        return _health(service)
    if name == "shell.dev.diagnose":
        return _diagnose(service)
    if name == "shell.dev.logs":
        return {"service_id": service.id, **service.output()}
    if name == "shell.dev.stop":
        if args["service_id"] != service.id:
            raise desktop_shell.changed()
        service.stop()
    if name in {"shell.dev.start", "shell.dev.restart"}:
        deadline = time.monotonic() + 4
        while service.process.poll() is None and time.monotonic() < deadline and not service.ready():
            time.sleep(0.1)
    return service.status()
