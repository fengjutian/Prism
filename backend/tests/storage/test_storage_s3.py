"""S3 兼容存储后端。

**为什么用 `MockTransport` 而不是起假服务器。** WebDAV 那边起真服务器是因为它的
协议复杂度在 HTTP 本身（Multi-Status、MKCOL、尾斜杠）；S3 的复杂度在**签名**，
而签名是「发出去之前」就定好的字符串——用 `MockTransport` 能同时断言 URL、查询
串、被签名的头，还不必在测试里实现一个 S3 服务端。

**签名必须有外部基准。** `test_sig_v4_matches_the_aws_documented_example` 用的是
AWS 官方文档里那个 GET Object 的例子（公开的 access key / secret / 期望签名）。
自己跟自己对账的签名测试只能防重构，防不了「从第一天就错」。

**验收口径。** 协议语义与本地实现一致：同样的 key 布局、同样的字节、同样的
「删空前缀是空操作」、同样的越界拒绝。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

from app.core.config import settings
from app.core.errors import ErrorCode
from app.services.storage import (
    S3StorageBackend,
    StorageBackend,
    StorageError,
    StorageKeyError,
    available_storage_backends,
    get_storage_backend,
)
from app.services.storage.s3 import sign_v4

# ---------------------------------------------------------------------------
# 假 S3（内存对象 + 分页）
# ---------------------------------------------------------------------------


class FakeS3:
    """够用的 S3 子集：PUT / GET / HEAD / DELETE / ListObjectsV2。"""

    def __init__(self, *, bucket: str = "bucket", page_size: int = 1000) -> None:
        self.bucket = bucket
        self.page_size = page_size
        self.objects: dict[str, bytes] = {}
        self.requests: list[httpx.Request] = []

    # -- 断言辅助 --
    def methods(self) -> list[str]:
        return [request.method for request in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = unquote(request.url.path)
        bucket_prefix = f"/{self.bucket}"
        host = request.url.host or ""
        if host.startswith(f"{self.bucket}."):
            # 虚拟主机式：桶在域名里，路径就是对象 key。
            key = path.lstrip("/")
        elif path.startswith(bucket_prefix):
            key = path[len(bucket_prefix) :].lstrip("/")
        else:
            return httpx.Response(404)
        method = request.method
        if method == "PUT":
            self.objects[key] = request.content
            return httpx.Response(200)
        if method == "GET" and "list-type" in request.url.params:
            return self._list(request)
        if method == "GET":
            if key not in self.objects:
                return httpx.Response(404)
            return httpx.Response(200, content=self.objects[key])
        if method == "HEAD":
            return httpx.Response(200 if key in self.objects else 404)
        if method == "DELETE":
            self.objects.pop(key, None)
            return httpx.Response(204)
        return httpx.Response(405)  # pragma: no cover

    def _list(self, request: httpx.Request) -> httpx.Response:
        prefix = request.url.params.get("prefix", "")
        token = request.url.params.get("continuation-token", "0")
        start = int(token or "0")
        matched = sorted(key for key in self.objects if key.startswith(prefix))
        page = matched[start : start + self.page_size]
        truncated = start + self.page_size < len(matched)
        entries = "".join(f"<Contents><Key>{key}</Key></Contents>" for key in page)
        next_token = str(start + self.page_size) if truncated else ""
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>"
            f"{entries}"
            f"<NextContinuationToken>{next_token}</NextContinuationToken>"
            "</ListBucketResult>"
        )
        return httpx.Response(200, content=body.encode("utf-8"))


@pytest.fixture
def fake() -> FakeS3:
    return FakeS3()


@pytest.fixture
def backend(fake: FakeS3, tmp_path: Path) -> S3StorageBackend:
    return S3StorageBackend(
        "https://minio.local:9000",
        "bucket",
        access_key="AKIATEST",
        secret_key="secret",
        prefix="tenant-a",
        cache_dir=tmp_path / "cache",
        transport=httpx.MockTransport(fake),
    )


# ---------------------------------------------------------------------------
# 1. 签名（外部基准）
# ---------------------------------------------------------------------------


def test_sig_v4_matches_the_aws_documented_example():
    """AWS 文档「Example: GET Object」的期望签名（公开示例值）。"""
    authorization = sign_v4(
        method="GET",
        host="examplebucket.s3.amazonaws.com",
        canonical_uri="/test.txt",
        query={},
        payload_hash=hashlib.sha256(b"").hexdigest(),
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        amz_date="20130524T000000Z",
        extra_headers={"range": "bytes=0-9"},
    )
    assert "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date" in authorization
    assert "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41" in authorization


# ---------------------------------------------------------------------------
# 2. 协议自洽（与本机实现同语义）
# ---------------------------------------------------------------------------


def test_managed_s3(backend, monkeypatch):
    from app.services.storage import registry
    from app.services.tooling.workspace.managed import ManagedWorkspace

    monkeypatch.setattr(settings, "workspace_storage_backend", "s3")
    monkeypatch.setattr(settings, "workspace_database_url", "")
    monkeypatch.setitem(registry._FACTORIES, "s3", lambda: backend)
    workspace = ManagedWorkspace("session-a")
    workspace.write("docs/plan.md", "shared")
    assert workspace.paths() == ["docs/plan.md"]
    assert workspace.read("docs/plan.md") == b"shared"
    assert ManagedWorkspace("session-b").paths() == []


def test_backend_satisfies_the_protocol(backend: S3StorageBackend):
    assert isinstance(backend, StorageBackend)


def test_write_then_read_is_byte_identical(backend: S3StorageBackend, fake: FakeS3):
    backend.write_bytes("a/b/c.txt", b"hello")
    assert fake.objects["tenant-a/a/b/c.txt"] == b"hello"
    assert backend.read_bytes("a/b/c.txt") == b"hello"


def test_write_from_copies_content(backend: S3StorageBackend, tmp_path: Path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"\x00\x01\x02")
    backend.write_from("copy/source.bin", source)
    assert backend.read_bytes("copy/source.bin") == b"\x00\x01\x02"


def test_exists_reflects_write_and_delete(backend: S3StorageBackend):
    assert backend.exists("a.txt") is False
    backend.write_bytes("a.txt", b"x")
    assert backend.exists("a.txt") is True
    backend.delete("a.txt")
    assert backend.exists("a.txt") is False


def test_delete_of_missing_key_is_a_noop(backend: S3StorageBackend):
    backend.delete("never/existed.txt")


def test_read_of_missing_key_raises_not_found(backend: S3StorageBackend):
    with pytest.raises(StorageError) as exc:
        backend.read_bytes("never/existed.txt")
    assert exc.value.code == ErrorCode.NOT_FOUND


def test_invalid_key_is_rejected_before_any_request(backend: S3StorageBackend, fake: FakeS3):
    # `a//b.txt` 不在其中：与本地实现一致，空段会被归一化掉而不是拒绝。
    for bad in ("../escape.txt", "/absolute.txt", "", "C:/windows.txt"):
        with pytest.raises(StorageKeyError):
            backend.write_bytes(bad, b"x")
    assert fake.requests == []


def test_delete_empty_prefix_is_a_noop(backend: S3StorageBackend, fake: FakeS3):
    backend.delete_prefix("")
    assert fake.requests == []


# ---------------------------------------------------------------------------
# 3. 请求形状（签名头、路径、查询编码）
# ---------------------------------------------------------------------------


def test_put_carries_a_v4_authorization_header(backend: S3StorageBackend, fake: FakeS3):
    backend.write_bytes("report.bin", b"payload")
    request = fake.requests[-1]
    assert request.url.path == "/bucket/tenant-a/report.bin"
    assert request.headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIATEST/")
    assert request.headers["x-amz-content-sha256"] == hashlib.sha256(b"payload").hexdigest()
    assert len(request.headers["x-amz-date"]) == 16


def test_virtual_host_style_puts_bucket_in_the_host(tmp_path: Path):
    virtual_host_fake = FakeS3(bucket="assets")
    backend = S3StorageBackend(
        "https://s3.example.com",
        "assets",
        access_key="AK",
        secret_key="SK",
        path_style=False,
        cache_dir=tmp_path / "cache",
        transport=httpx.MockTransport(virtual_host_fake),
    )
    backend.write_bytes("a.txt", b"x")
    request = virtual_host_fake.requests[-1]
    assert request.url.host == "assets.s3.example.com"
    assert request.url.path == "/a.txt"


def test_list_query_uses_percent_encoding_not_plus(fake: FakeS3, tmp_path: Path):
    """`httpx` 的 `params=` 会把空格编成 `+`；SigV4 要求 `%20`。"""
    backend = S3StorageBackend(
        "https://minio.local:9000",
        "bucket",
        access_key="AK",
        secret_key="SK",
        prefix="a b",
        cache_dir=tmp_path / "cache",
        transport=httpx.MockTransport(fake),
    )
    backend.list_keys("")
    request = fake.requests[-1]
    assert "prefix=a%20b" in str(request.url)
    assert "list-type=2" in str(request.url)


# ---------------------------------------------------------------------------
# 4. 列举与批量删除
# ---------------------------------------------------------------------------


def test_list_keys_strips_the_configured_prefix_and_skips_directory_markers(
    backend: S3StorageBackend, fake: FakeS3
):
    fake.objects["tenant-a/a.txt"] = b"1"
    fake.objects["tenant-a/dir/b.txt"] = b"2"
    fake.objects["tenant-a/dir/"] = b""  # 目录占位对象
    fake.objects["other/c.txt"] = b"3"

    assert backend.list_keys() == ["a.txt", "dir/b.txt"]


def test_list_keys_follows_continuation_tokens(fake: FakeS3, tmp_path: Path):
    for index in range(5):
        fake.objects[f"k{index}.txt"] = b"x"
    fake.page_size = 2
    backend = S3StorageBackend(
        "https://minio.local:9000",
        "bucket",
        access_key="AK",
        secret_key="SK",
        cache_dir=tmp_path / "cache",
        transport=httpx.MockTransport(fake),
    )
    assert backend.list_keys() == [f"k{index}.txt" for index in range(5)]
    # 5 条 / 每页 2 条 → 3 次 LIST（最后一页不足 2 条时 IsTruncated=false）。
    assert fake.methods().count("GET") == 3


def test_delete_prefix_removes_objects_and_the_marker(backend: S3StorageBackend, fake: FakeS3):
    fake.objects["tenant-a/dir/a.txt"] = b"1"
    fake.objects["tenant-a/dir/b.txt"] = b"2"
    fake.objects["tenant-a/keep.txt"] = b"3"
    backend.delete_prefix("dir")
    assert fake.objects == {"tenant-a/keep.txt": b"3"}


# ---------------------------------------------------------------------------
# 5. materialize
# ---------------------------------------------------------------------------


def test_materialize_downloads_into_the_cache_dir(backend: S3StorageBackend, tmp_path: Path):
    backend.write_bytes("shots/page.png", b"\x89PNG")
    local = backend.materialize("shots/page.png")
    assert local.parent == (tmp_path / "cache").resolve()
    assert local.suffix == ".png"
    assert local.read_bytes() == b"\x89PNG"


def test_materialize_redownloads_instead_of_serving_a_stale_cache(backend: S3StorageBackend):
    backend.write_bytes("data.json", b'{"v":1}')
    first = backend.materialize("data.json")
    backend.write_bytes("data.json", b'{"v":2}')
    second = backend.materialize("data.json")
    assert first == second
    assert second.read_bytes() == b'{"v":2}'


def test_root_path_is_none_for_remote_backends(backend: S3StorageBackend):
    assert backend.root_path() is None


# ---------------------------------------------------------------------------
# 6. 配置校验
# ---------------------------------------------------------------------------


def test_missing_endpoint_is_reported(tmp_path: Path):
    with pytest.raises(StorageError, match="STORAGE_S3_ENDPOINT"):
        S3StorageBackend("", "bucket", access_key="AK", secret_key="SK", cache_dir=tmp_path)


def test_missing_bucket_is_reported(tmp_path: Path):
    with pytest.raises(StorageError, match="STORAGE_S3_BUCKET"):
        S3StorageBackend("https://minio:9000", "", access_key="AK", secret_key="SK", cache_dir=tmp_path)


def test_missing_credentials_are_reported(tmp_path: Path):
    with pytest.raises(StorageError, match="STORAGE_S3_ACCESS_KEY"):
        S3StorageBackend("https://minio:9000", "bucket", access_key="", secret_key="", cache_dir=tmp_path)


def test_endpoint_must_not_carry_userinfo(tmp_path: Path):
    with pytest.raises(StorageError, match="不能带用户名密码"):
        S3StorageBackend(
            "https://user:pw@minio:9000",
            "bucket",
            access_key="AK",
            secret_key="SK",
            cache_dir=tmp_path,
        )


def test_invalid_prefix_is_rejected(tmp_path: Path):
    with pytest.raises(StorageError, match="前缀不合法"):
        S3StorageBackend(
            "https://minio:9000",
            "bucket",
            access_key="AK",
            secret_key="SK",
            prefix="../escape",
            cache_dir=tmp_path,
        )


# ---------------------------------------------------------------------------
# 7. 注册表
# ---------------------------------------------------------------------------


def test_s3_is_registered():
    assert "s3" in available_storage_backends()


def test_unconfigured_s3_backend_fails_loudly(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "storage_s3_endpoint", "")
    monkeypatch.setattr(settings, "storage_s3_bucket", "")
    with pytest.raises(StorageError, match="STORAGE_S3_ENDPOINT"):
        get_storage_backend()


def test_configured_s3_backend_is_built_from_settings(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "storage_s3_endpoint", "https://minio:9000")
    monkeypatch.setattr(settings, "storage_s3_bucket", "bucket")
    monkeypatch.setattr(settings, "storage_s3_access_key", "AK")
    monkeypatch.setattr(settings, "storage_s3_secret_key", "SK")
    monkeypatch.setattr(settings, "storage_s3_prefix", "prism")
    monkeypatch.setattr(settings, "storage_s3_cache_dir", str(tmp_path / "cache"))
    backend = get_storage_backend()
    assert isinstance(backend, S3StorageBackend)
