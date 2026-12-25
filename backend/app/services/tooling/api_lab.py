"""Bounded loopback HTTP fixtures. Only the owning agent can dispatch tool requests."""

import http.client
import json
import secrets
import socket
import threading
import time
from collections import deque
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import authorized_local_directory

from . import api_examples as ex

_HOST = "127.0.0.1"
_TTL = 300
_lock = threading.RLock()
_quota = threading.BoundedSemaphore(12)
_running: dict[str, "_Server"] = {}


def _match(routes, method, path):
    if (method, path) in routes:
        return path
    parts = path.split("/")
    candidates = []
    for verb, pat in routes:
        tokens = pat.split("/")
        if (
            verb == method
            and len(tokens) == len(parts)
            and all(x == y or (x == "{}" and y) for x, y in zip(tokens, parts, strict=True))
        ):
            candidates.append(pat)
    return min(candidates, key=lambda p: (p.count("{}"), p), default=None)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _reply(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve(self):
        srv = self.server
        if (
            self.headers.get("Host") != srv.host
            or not self.path.startswith(srv.prefix + "/")
            or srv.closed.is_set()
            or time.monotonic() >= srv.deadline
        ):
            return self._reply(404, b"{}")
        try:
            authorized_local_directory(srv.grant)
        except AppError:
            srv.closed.set()
            return self._reply(410, b"{}")
        path = self.path[len(srv.prefix) :].split("?", 1)[0]
        try:
            ex.check_request({"method": self.command, "route": path})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 65536 or "Transfer-Encoding" in self.headers:
                raise ValueError
            if size:
                json.loads(self.rfile.read(size))
            selected = int(self.headers.get("X-Prism-Status", "0"))
        except (ValueError, RecursionError):
            return self._reply(400, b"{}")
        if srv.closed.is_set() or time.monotonic() >= srv.deadline:
            return self._reply(410, b"{}")
        pattern = _match(srv.routes, self.command, path)
        choices = srv.routes.get((self.command, pattern), {})
        code = selected or min(choices, default=404)
        found = code in choices
        if not found:
            code = 404
        with srv.guard:
            srv.history.append({"method": self.command, "template": pattern, "status": code, "matched": found})
        self._reply(code, choices.get(code, b"{}") if found else b"{}")

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve


class _Server(HTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(2)
        with self.guard:
            if self.closed.is_set():
                conn.close()
                raise OSError
            self.active = conn
        return conn, addr

    def shutdown_request(self, request):
        with self.guard:
            self.active = None
        super().shutdown_request(request)

    def expire(self):
        self.closed.set()
        with self.guard:
            if self.active is not None:
                with suppress(OSError):
                    self.active.shutdown(socket.SHUT_RDWR)

    def handle_error(self, request, client_address):
        pass

    def __init__(self, routes, grant):
        self.grant = grant
        self.routes = routes
        self.id = uuid4().hex
        self.prefix = "/" + secrets.token_urlsafe(24)
        self.history = deque(maxlen=80)
        self.guard = threading.Lock()
        self.active = None
        self.closed = threading.Event()
        self.deadline = time.monotonic() + _TTL
        self.timeout = 0.15
        super().__init__((_HOST, 0), _Handler)
        self.host = f"{_HOST}:{self.server_address[1]}"
        self.worker = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        timer = threading.Timer(_TTL, self.expire)
        try:
            timer.start()
            while not self.closed.is_set() and time.monotonic() < self.deadline:
                self.handle_request()
        finally:
            timer.cancel()
            self.closed.set()
            self.server_close()
            _quota.release()
            with _lock:
                for owner, service in list(_running.items()):
                    if service is self:
                        del _running[owner]

    def stop(self):
        self.expire()
        self.worker.join(timeout=3)

    def info(self):
        return {
            "service_id": self.id,
            "running": not self.closed.is_set(),
            "routes": len(self.routes),
            "remaining_seconds": max(0, int(self.deadline - time.monotonic())),
        }


def _launch(routes, grant):
    if not _quota.acquire(blocking=False):
        raise ex.invalid()
    service = None
    try:
        service = _Server(routes, grant)
        service.worker.start()
        return service
    except Exception:
        if service:
            service.server_close()
        _quota.release()
        raise


@contextmanager
def _temporary(routes, grant):
    server = _launch(routes, grant)
    try:
        yield server
    finally:
        server.stop()


def _pointer(value, path):
    if path and not path.startswith("/"):
        raise ValueError
    for part in path.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            if not key.isascii() or not key.isdigit() or len(key) > 9 or str(int(key)) != key:
                raise KeyError
            value = value[int(key)]
        elif isinstance(value, dict):
            value = value[key]
        else:
            raise KeyError
    return value


def _request(server, a):
    ex.check_request(a)
    if server.closed.is_set() or time.monotonic() >= server.deadline:
        raise ex.invalid()
    variant = a.get("response_status", 0)
    choices = server.routes.get((a["method"], _match(server.routes, a["method"], a["route"])), {})
    matched = variant in choices if variant else bool(choices)
    start = time.monotonic()
    conn = http.client.HTTPConnection(_HOST, server.server_address[1], timeout=3)
    try:
        conn.connect()
        if server.closed.is_set():
            raise ex.invalid()
        conn.request(
            a["method"],
            server.prefix + a["route"],
            body=ex.encode(a["body"]) if "body" in a else None,
            headers={"Content-Type": "application/json", "X-Prism-Status": str(variant)},
        )
        with conn.getresponse() as response:
            payload = json.loads(response.read(65537))
            status = response.status
    finally:
        conn.close()
    row = {
        "method": a["method"],
        "route": a["route"],
        "status": status,
        "matched": matched,
        "ms": round(1000 * (time.monotonic() - start), 2),
    }
    if "expected_status" not in a:
        return {**row, "body": payload}
    row["status_ok"] = status == a["expected_status"]
    if "pointer" in a:
        try:
            actual = _pointer(payload, a["pointer"])
            row["value_ok"] = json.dumps(actual, sort_keys=True) == json.dumps(a["expected"], sort_keys=True)
        except (IndexError, KeyError):
            row["value_ok"] = False
    row["passed"] = matched and row["status_ok"] and row.get("value_ok", True)
    return row


def _suite(server, tests):
    rows = [_request(server, row) for row in tests]
    passed = sum(r["passed"] for r in rows)
    return {"passed": passed, "failed": len(rows) - passed, "total": len(rows), "results": rows}


def _run(owner, grant, name, a):
    op = name.split(".")[1]
    if "path" in a:
        routes = ex.examples(ex.load(a["path"], grant), op)
        if op == "test_report":
            tests = ex.cases(a["cases"], grant)
            with _temporary(routes, grant) as service:
                return "json", ex.encode(_suite(service, tests))
        if op != "mock_start":
            return routes
    if not owner:
        raise ex.invalid()
    with _lock:
        service = _running.get(owner)
        if service and (service.closed.is_set() or service.grant != grant):
            service.expire()
            del _running[owner]
            service = None
        if op == "mock_start":
            if service:
                raise AppError(ErrorCode.CONFLICT, "当前 Agent 已有 Mock 服务，请先停止。", status_code=409)
            service = _launch(routes, grant)
            _running[owner] = service
            return {**service.info(), "base_url": "http://" + service.host + service.prefix}
        if op == "mock_status":
            return service.info() if service else {"running": False}
        if not service or service.id != a.get("service_id"):
            raise AppError(ErrorCode.VALIDATION_ERROR, "Mock 服务已失效或不属于当前 Agent。", status_code=422)
    if op == "mock_stop":
        service.stop()
        return service.info()
    if op == "mock_history":
        with service.guard:
            return {"requests": list(service.history)}
    if op == "test_suite":
        return _suite(service, ex.cases(a["cases"], grant))
    return _request(service, a)


def execute(owner, grant, name, a):
    try:
        authorized_local_directory(grant)
        return _run(owner, grant, name, a)
    except AppError:
        raise
    except (
        ValueError,
        TypeError,
        AttributeError,
        IndexError,
        KeyError,
        RecursionError,
        OverflowError,
        OSError,
        http.client.HTTPException,
    ) as exc:
        raise ex.invalid() from exc
