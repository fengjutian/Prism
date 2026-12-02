"""WebDAV 存储后端。

**用真的 HTTP 验，不 mock 掉 httpx。** 这里起一个本地假 WebDAV 服务器
（`http.server` + `threading.Thread`），把 `PUT` / `GET` / `DELETE` / `HEAD` /
`PROPFIND` / `MKCOL` 都实现一遍——协议层的坑（状态码、Multi-Status XML、
href 的 base 前缀、目录的尾斜杠）只有在真发请求时才暴露得出来。

**验收口径。** 协议语义必须与本地实现一致：同样的 key 布局、同样的字节、
同样的越界拒绝、同样的「删空前缀等于删整个根」的克制。
"""

from __future__ import annotations

import posixpath
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.storage import (
    StorageBackend,
    StorageKeyError,
    WebDavStorageBackend,
    available_storage_backends,
    get_storage_backend,
)

# ---------------------------------------------------------------------------
# 假 WebDAV 服务器
# ---------------------------------------------------------------------------


class _FakeWebDavServer(ThreadingHTTPServer):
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
        return f"http://{host}:{port}/dav/"

    def normalize(self, raw_path: str) -> str:
        path = unquote(urlsplit(raw_path).path)
        if not path.startswith("/"):
            path = "/" + path
        if len(path) > 1:
            path = path.rstrip("/") or "/"
        return path


class _FakeWebDavHandler(BaseHTTPRequestHandler):
    """`PUT` / `GET` / `DELETE` / `HEAD` / `PROPFIND` / `MKCOL` 的最小实现。"""

    protocol_version = "HTTP/1.1"
    server_version = "FakeWebDAV/1.0"

    # ---- 工具 ----

    @property
    def store(self) -> _FakeWebDavServer:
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


# ---------------------------------------------------------------------------
# fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def webdav_server():
    server = _FakeWebDavServer(("127.0.0.1", 0), _FakeWebDavHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def backend(webdav_server: _FakeWebDavServer, tmp_path: Path) -> WebDavStorageBackend:
    return WebDavStorageBackend(
        webdav_server.base_url,
        username="user",
        password="secret",
        cache_dir=tmp_path / "cache",
    )


# ---------------------------------------------------------------------------
# 协议自洽
# ---------------------------------------------------------------------------


def test_webdav_backend_satisfies_the_protocol(backend: WebDavStorageBackend):
    assert isinstance(backend, StorageBackend)


def test_write_then_read_is_byte_identical(backend: WebDavStorageBackend):
    backend.write_bytes("a/b/c.txt", b"hello")
    assert backend.read_bytes("a/b/c.txt") == b"hello"


def test_write_from_copies_content(backend: WebDavStorageBackend, tmp_path: Path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"\x00\x01\x02")
    backend.write_from("copy/source.bin", source)
    assert backend.read_bytes("copy/source.bin") == b"\x00\x01\x02"


def test_write_from_ignores_permission_bits(backend: WebDavStorageBackend, tmp_path: Path):
    """只复制内容，不复制权限位——源文件只读也照样传得上去。"""
    source = tmp_path / "readonly.bin"
    source.write_bytes(b"payload")
    source.chmod(0o400)
    backend.write_from("copy/readonly.bin", source)
    assert backend.read_bytes("copy/readonly.bin") == b"payload"


def test_exists_reflects_write_and_delete(backend: WebDavStorageBackend):
    assert backend.exists("a.txt") is False
    backend.write_bytes("a.txt", b"x")
    assert backend.exists("a.txt") is True
    backend.delete("a.txt")
    assert backend.exists("a.txt") is False


def test_delete_of_missing_key_is_a_noop(backend: WebDavStorageBackend):
    backend.delete("never/existed.txt")  # 本来就没有，也不算失败


def test_read_of_missing_key_raises(backend: WebDavStorageBackend):
    with pytest.raises(AppError):
        backend.read_bytes("never/existed.txt")


# ---------------------------------------------------------------------------
# 嵌套 key：逐级 MKCOL
# ---------------------------------------------------------------------------


def test_nested_key_creates_parent_collections(backend: WebDavStorageBackend, webdav_server):
    backend.write_bytes("a/b/c.txt", b"deep")
    assert backend.read_bytes("a/b/c.txt") == b"deep"
    mkcols = [path for method, path in webdav_server.calls if method == "MKCOL"]
    assert mkcols == ["/dav/a", "/dav/a/b"]


def test_write_twice_reuses_existing_collections(backend: WebDavStorageBackend, webdav_server):
    backend.write_bytes("a/b/c.txt", b"1")
    webdav_server.calls.clear()
    backend.write_bytes("a/b/d.txt", b"2")
    mkcols = [path for method, path in webdav_server.calls if method == "MKCOL"]
    # 目录已经在了：MKCOL 幂等（405），不能报错。
    assert mkcols == ["/dav/a", "/dav/a/b"]
    assert backend.read_bytes("a/b/d.txt") == b"2"


# ---------------------------------------------------------------------------
# list_keys
# ---------------------------------------------------------------------------


def test_list_keys_is_recursive_and_root_relative(backend: WebDavStorageBackend):
    backend.write_bytes("root.txt", b"1")
    backend.write_bytes("sub/dir/leaf.txt", b"2")
    backend.write_bytes("other/skip.txt", b"3")
    assert backend.list_keys() == ["other/skip.txt", "root.txt", "sub/dir/leaf.txt"]
    assert backend.list_keys("sub") == ["sub/dir/leaf.txt"]
    assert backend.list_keys("sub/dir") == ["sub/dir/leaf.txt"]


def test_list_keys_of_missing_prefix_is_empty(backend: WebDavStorageBackend):
    assert backend.list_keys("nothing/here") == []


def test_list_keys_of_empty_collection_is_empty(backend: WebDavStorageBackend):
    backend.write_bytes("other/file.txt", b"1")
    # 目录存在但里面没有文件 → 空列表。
    backend.write_bytes("empty/placeholder.txt", b"x")
    backend.delete("empty/placeholder.txt")
    assert backend.list_keys("empty") == []


def test_list_keys_strips_the_base_prefix(backend: WebDavStorageBackend, webdav_server):
    """href 里带 base 前缀，必须被剥掉——否则 key 会多出一截 `/dav/`。"""
    backend.write_bytes("sub/file.txt", b"1")
    assert backend.list_keys("sub") == ["sub/file.txt"]
    assert backend.list_keys() == ["sub/file.txt"]
    # PROPFIND 打的是集合 URL（带 base 前缀与尾斜杠）。
    propfind_paths = [path for method, path in webdav_server.calls if method == "PROPFIND"]
    assert propfind_paths
    assert all(path.startswith("/dav") for path in propfind_paths)
    assert all(not key.startswith("/dav") for key in backend.list_keys())


# ---------------------------------------------------------------------------
# delete_prefix
# ---------------------------------------------------------------------------


def test_delete_prefix_removes_the_whole_subtree(backend: WebDavStorageBackend):
    backend.write_bytes("skills/t/a.md", b"1")
    backend.write_bytes("skills/t/nested/b.md", b"2")
    backend.write_bytes("skills/other/c.md", b"3")
    backend.delete_prefix("skills/t")
    assert backend.list_keys() == ["skills/other/c.md"]


def test_delete_prefix_of_missing_path_is_a_noop(backend: WebDavStorageBackend):
    backend.delete_prefix("not/there")
    assert backend.list_keys() == []


def test_delete_prefix_with_empty_prefix_keeps_the_remote_root(backend: WebDavStorageBackend):
    """空前缀等于「删掉整个远端根」——永远不做（与本地实现一致）。"""
    backend.write_bytes("keep/me.txt", b"1")
    backend.delete_prefix("")
    assert backend.list_keys() == ["keep/me.txt"]


def test_delete_prefix_of_a_file_is_a_noop(backend: WebDavStorageBackend):
    """前缀是文件时不动它——本地实现对文件前缀也是空操作。"""
    backend.write_bytes("a.txt", b"1")
    backend.delete_prefix("a.txt")
    assert backend.list_keys() == ["a.txt"]


# ---------------------------------------------------------------------------
# materialize：本地缓存
# ---------------------------------------------------------------------------


def test_materialize_returns_a_real_host_path(backend: WebDavStorageBackend):
    backend.write_bytes("download/report.bin", b"payload")
    path = backend.materialize("download/report.bin")
    assert path.is_file()
    assert path.read_bytes() == b"payload"
    assert path == path.resolve()


def test_materialize_uses_the_configured_cache_dir(backend: WebDavStorageBackend, tmp_path: Path):
    backend.write_bytes("download/report.bin", b"payload")
    path = backend.materialize("download/report.bin")
    assert path.parent == (tmp_path / "cache").resolve()


def test_materialize_returns_the_same_path_twice(backend: WebDavStorageBackend):
    backend.write_bytes("download/report.bin", b"payload")
    first = backend.materialize("download/report.bin")
    second = backend.materialize("download/report.bin")
    assert first == second


def test_materialize_refreshes_when_remote_content_changes(backend: WebDavStorageBackend):
    backend.write_bytes("download/report.bin", b"v1")
    first = backend.materialize("download/report.bin")
    assert first.read_bytes() == b"v1"
    # 远端内容变了：缓存不能拿旧内容糊弄执行器。
    backend.write_bytes("download/report.bin", b"v2")
    second = backend.materialize("download/report.bin")
    assert second == first
    assert second.read_bytes() == b"v2"


def test_materialize_of_missing_key_raises(backend: WebDavStorageBackend):
    with pytest.raises(AppError):
        backend.materialize("never/existed.bin")


def test_root_path_is_none_for_a_remote_backend(backend: WebDavStorageBackend):
    assert backend.root_path() is None
    assert isinstance(backend.cache_dir(), Path)


# ---------------------------------------------------------------------------
# key 安全
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "/etc/passwd",  # 绝对路径
        "/",
        "..",  # 上一级
        "../etc/passwd",
        "a/../../etc/passwd",
        "C:\\windows\\system32",  # Windows 盘符
        "C:/windows/system32",
        "",  # 空串
        "   ",
        "a" * 401,  # 超长（上限 400）
    ],
)
def test_unsafe_keys_are_rejected(backend: WebDavStorageBackend, key: str):
    with pytest.raises(StorageKeyError):
        backend.write_bytes(key, b"x")
    with pytest.raises(StorageKeyError):
        backend.materialize(key)
    if key:  # 空前缀在 list_keys 里是合法的（「列出全部」）
        with pytest.raises(StorageKeyError):
            backend.list_keys(key)


def test_unsafe_keys_do_not_write_anything(backend: WebDavStorageBackend, webdav_server):
    with pytest.raises(StorageKeyError):
        backend.write_bytes("../escape.txt", b"x")
    assert not any(path.endswith("escape.txt") for _method, path in webdav_server.calls)
    assert backend.list_keys() == []


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_webdav_is_registered_at_startup():
    assert "webdav" in available_storage_backends()


def test_registry_returns_the_webdav_backend(
    monkeypatch: pytest.MonkeyPatch, webdav_server: _FakeWebDavServer, tmp_path: Path
):
    monkeypatch.setattr(settings, "storage_backend", "webdav")
    monkeypatch.setattr(settings, "storage_webdav_url", webdav_server.base_url)
    monkeypatch.setattr(settings, "storage_webdav_username", "user")
    monkeypatch.setattr(settings, "storage_webdav_password", "secret")
    monkeypatch.setattr(settings, "storage_webdav_cache_dir", str(tmp_path / "cache"))
    backend = get_storage_backend()
    assert isinstance(backend, WebDavStorageBackend)
    # 配置成 webdav 之后是真的能用：走一遍完整链路。
    backend.write_bytes("via/registry.txt", b"ok")
    assert backend.read_bytes("via/registry.txt") == b"ok"


def test_webdav_without_url_fails_loudly(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "storage_backend", "webdav")
    monkeypatch.setattr(settings, "storage_webdav_url", "")
    with pytest.raises(AppError) as excinfo:
        get_storage_backend()
    assert "STORAGE_WEBDAV_URL" in excinfo.value.message


def test_default_cache_dir_follows_artifact_dir(
    monkeypatch: pytest.MonkeyPatch, webdav_server: _FakeWebDavServer, tmp_path: Path
):
    monkeypatch.setattr(settings, "artifact_dir", str(tmp_path / "artifacts"))
    backend = WebDavStorageBackend(webdav_server.base_url)
    assert backend.cache_dir() == (tmp_path / "artifacts" / ".webdav-cache").resolve()


def test_timeout_constant_is_not_shared_with_mcp():
    """超时是模块自己的常量：不能偷偷复用 MCP 的调用预算。"""
    import app.services.storage.webdav as webdav_module

    source = Path(webdav_module.__file__).read_text(encoding="utf-8")
    assert "settings.mcp_timeout_seconds" not in source
    assert webdav_module._WEBDAV_TIMEOUT_SECONDS == 30.0
