"""Local WebDAV server shared by storage and backup tests."""

from __future__ import annotations

import posixpath
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit


class FakeWebDavServer(ThreadingHTTPServer):
    """一个只实现「够用」的 WebDAV 集合服务器。

    集合挂在 `/dav` 下；文件与目录分别存在 `files` / `collections` 里。
    """

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(address, handler)
        self.files: dict[str, bytes] = {}
        self.collections: set[str] = {"/dav"}
        # 记录调用序列，用来断言「逐级 MKCOL」这类协议动作。
        self.calls: list[tuple[str, str]] = []

    @property
    def base_url(self) -> str:
        host, port = self.server_address[0], self.server_address[1]
        assert isinstance(host, str)
        return f"http://{host}:{port}/dav/"

    def normalize(self, raw_path: str) -> str:
        path = unquote(urlsplit(raw_path).path)
        if not path.startswith("/"):
            path = "/" + path
        if len(path) > 1:
            path = path.rstrip("/") or "/"
        return path


class FakeWebDavHandler(BaseHTTPRequestHandler):
    """`PUT` / `GET` / `DELETE` / `HEAD` / `PROPFIND` / `MKCOL` 的最小实现。"""

    protocol_version = "HTTP/1.1"
    server_version = "FakeWebDAV/1.0"

    # ---- 工具 ----

    @property
    def store(self) -> FakeWebDavServer:
        return self.server  # type: ignore[return-value]

    def log_message(self, format: str, *args: object) -> None:
        """别把访问日志糊到测试输出里。"""

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _respond(self, status: int, body: bytes = b"") -> None:
        self.send_response(status)
        # 204 没有 body，也不能带 Content-Length，否则 keep-alive 会错位。
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    # ---- 方法 ----

    def do_PUT(self) -> None:
        body = self._read_body()
        path = self.store.normalize(self.path)
        self.store.calls.append(("PUT", path))
        if posixpath.dirname(path) not in self.store.collections:
            self._respond(409)
            return
        self.store.files[path] = body
        self._respond(201)

    def do_GET(self) -> None:
        path = self.store.normalize(self.path)
        self.store.calls.append(("GET", path))
        if path in self.store.files:
            payload = self.store.files[path]
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if path in self.store.collections:
            self._respond(200)
            return
        self._respond(404)

    def do_HEAD(self) -> None:
        self._read_body()
        path = self.store.normalize(self.path)
        self.store.calls.append(("HEAD", path))
        if path in self.store.files:
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.store.files[path])))
            self.end_headers()
            return
        if path in self.store.collections:
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._respond(404)

    def do_DELETE(self) -> None:
        self._read_body()
        path = self.store.normalize(self.path)
        self.store.calls.append(("DELETE", path))
        if path in self.store.files:
            del self.store.files[path]
            self._respond(204)
            return
        if path in self.store.collections:
            prefix = f"{path}/"
            for key in [k for k in self.store.files if k.startswith(prefix)]:
                del self.store.files[key]
            for key in [k for k in self.store.collections if k.startswith(prefix)]:
                self.store.collections.discard(key)
            self.store.collections.discard(path)
            self._respond(204)
            return
        self._respond(404)

    def do_MKCOL(self) -> None:
        self._read_body()
        path = self.store.normalize(self.path)
        self.store.calls.append(("MKCOL", path))
        if path in self.store.collections:
            self._respond(405)  # 已经存在
            return
        if posixpath.dirname(path) not in self.store.collections:
            self._respond(409)  # 父目录不存在
            return
        self.store.collections.add(path)
        self._respond(201)

    def do_PROPFIND(self) -> None:
        self._read_body()
        path = self.store.normalize(self.path)
        self.store.calls.append(("PROPFIND", path))
        if path not in self.store.collections and path not in self.store.files:
            self._respond(404)
            return
        depth = (self.headers.get("Depth") or "1").strip()
        entries: list[tuple[str, bool]] = []
        if path in self.store.collections:
            entries.append((path, True))
            if depth != "0":
                children = set(self.store.collections) | set(self.store.files)
                for child in sorted(children):
                    if posixpath.dirname(child) == path:
                        entries.append((child, child in self.store.collections))
        else:
            entries.append((path, False))
        self._respond(207, _multistatus_xml(entries, self.store.files))


def _multistatus_xml(entries: list[tuple[str, bool]], files: dict[str, bytes]) -> bytes:
    """把 `(路径, 是否目录)` 列表编成 `207 Multi-Status` 的 XML。"""
    chunks = ['<?xml version="1.0" encoding="utf-8"?>', '<D:multistatus xmlns:D="DAV:">']
    for path, is_collection in entries:
        href = quote(path) + ("/" if is_collection else "")
        chunks.append(f"<D:response><D:href>{href}</D:href><D:propstat><D:prop>")
        if is_collection:
            chunks.append("<D:resourcetype><D:collection/></D:resourcetype>")
        else:
            chunks.append("<D:resourcetype/>")
            chunks.append(f"<D:getcontentlength>{len(files.get(path, b''))}</D:getcontentlength>")
        chunks.append("</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")
    chunks.append("</D:multistatus>")
    return "".join(chunks).encode("utf-8")


@contextmanager
def serve_fake_webdav():
    server = FakeWebDavServer(("127.0.0.1", 0), FakeWebDavHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
