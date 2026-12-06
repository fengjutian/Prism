"""S3 兼容对象存储后端（AWS S3 / MinIO / 阿里云 OSS / 火山 TOS）。

## 为什么不用 boto3

`boto3` 会把「认证、重试、分页、传输」全部收进一个不可 mock 的客户端里：测试要么
连真实桶，要么打桩到 `botocore` 内部；它还会把整条 AWS SDK 拖进镜像。本仓已经有
`httpx`，而对象存储需要的四个动词（`PUT` / `GET` / `DELETE` / `LIST`）加一个
`HEAD` 都是普通 HTTP——签名是唯一需要自己写的东西。

这也与仓库里另外两处取舍一致：不引 `ollama` SDK（不可 mock）、不引厂商连接器 SDK
（长期维护负担）。

## 这里说的「S3」是协议，不是 AWS 这一家

MinIO、阿里云 OSS、火山 TOS 都提供 S3 兼容端点，所以 `STORAGE_BACKEND=s3` +
各自的 endpoint 就够用，不需要为每家再写一个后端。差异只有两处，都已配置化：

- `STORAGE_S3_PATH_STYLE`：MinIO 默认路径式（`/bucket/key`），AWS/OSS 常用
  虚拟主机式（`bucket.endpoint/key`）；
- `STORAGE_S3_REGION`：签名作用域里要用，MinIO 默认 `us-east-1`。

## SigV4 的三个坑

1. **签名里的 `host` 必须与实际发出去的 `Host` 头逐字一致**。虚拟主机式下 host
   带桶名（`bucket.example.com`），路径式下不带——写错就是 `SignatureDoesNotMatch`，
   而错误信息只说签名不匹配，不会告诉你 host 拼错了。
2. **不要双重编码**。S3 的 canonical URI 只编码一次；按通用 SigV4 规范再编码一次
   会让含空格、中文的 key 全部签名失败。
3. **查询串必须自己拼**。`httpx` 的 `params=` 会把空格编成 `+`，而 SigV4 要求
   `%20`；两边不一致时签名对不上。所以这里统一先编码、再拼 URL、再签名。

## `materialize` 与远端对象

与 WebDAV 后端同一套办法：远端对象没有本地路径，先落到受控缓存目录再交出去
（下载接口要 `FileResponse`，输入挂载要 Rust 执行器）。每次调用都重新下载并原子
覆盖——对象会变，缓存住旧内容等于把过期数据交给执行器。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

import httpx
from defusedxml import ElementTree as DefusedET

from app.core.config import settings
from app.core.errors import ErrorCode
from app.services.storage.base import StorageError, StorageKeyError
from app.services.storage.keys import normalize_key

# 与 WebDAV 后端一样：存储 I/O 的预算，不复用「一次工具调用」的 MCP 超时。
_S3_TIMEOUT_SECONDS = 30.0
_S3_CONNECT_TIMEOUT_SECONDS = 10.0

# 一次 LIST 最多返回 1000 个 key；分页上限防「服务端忽略 continuation-token」时死循环。
_LIST_PAGE_LIMIT = 10_000

# 成功状态码。
_PUT_OK = {200, 201, 204}
_GET_OK = {200, 206}
_DELETE_OK = {200, 204, 404}

# 错误体最多回显多少字符：够看出问题，又不把整个响应塞进消息。
_ERROR_BODY_LIMIT = 200

_S3_NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}

# 缓存文件名的后缀：只保留「像扩展名」的片段。
_SAFE_SUFFIX = re.compile(r"^\.[A-Za-z0-9]{1,16}$")


# ---------------------------------------------------------------------------
# SigV4
# ---------------------------------------------------------------------------


def sign_v4(
    *,
    method: str,
    host: str,
    canonical_uri: str,
    query: dict[str, str],
    payload_hash: str,
    access_key: str,
    secret_key: str,
    region: str,
    amz_date: str,
    extra_headers: dict[str, str] | None = None,
) -> str:
    """返回 `Authorization` 头的值。

    单独抽成函数是为了能被测试直接调用：签名是整个后端里唯一「错了也只是 403」
    的地方，必须能脱离网络验证。`canonical_uri` 传的是**已编码**的路径（编码只做
    一次，见模块说明）。
    """
    date_stamp = amz_date[:8]
    service = "s3"

    headers = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    for name, value in (extra_headers or {}).items():
        # 参与签名的头必须**原样**发出去；这里统一小写并去掉首尾空白。
        headers[name.lower()] = value.strip()
    signed_header_names = ";".join(sorted(headers))
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in sorted(headers))
    canonical_query = "&".join(f"{_uri_encode(key)}={_uri_encode(value)}" for key, value in sorted(query.items()))
    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_header_names,
            payload_hash,
        ]
    )
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    signing_key = _signing_key(secret_key, date_stamp, region, service)
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={signed_header_names}, Signature={signature}"
    )


def _signing_key(secret_key: str, date_stamp: str, region: str, service: str) -> bytes:
    key = f"AWS4{secret_key}".encode()
    for part in (date_stamp, region, service, "aws4_request"):
        key = hmac.new(key, part.encode("utf-8"), hashlib.sha256).digest()
    return key


def _uri_encode(value: str) -> str:
    """SigV4 的编码规则：只保留 unreserved 字符，空格编成 `%20`。"""
    return quote(value, safe="-_.~")


def _path_encode(path: str) -> str:
    """把路径逐段编码；`/` 保留，避免把桶名与 key 的分隔符编掉。"""
    return quote(path, safe="/-_.~")


# ---------------------------------------------------------------------------
# 后端
# ---------------------------------------------------------------------------


class S3StorageBackend:
    """把 key 映射到 `s3://{bucket}/{prefix}/{key}`。

    key 的校验与其它后端一致（`normalize_key`），不在这里另写一套路径规则。
    """

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        *,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        prefix: str = "",
        path_style: bool = True,
        cache_dir: Path | str | None = None,
        timeout: float = _S3_TIMEOUT_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._scheme, self._netloc, self._base_path = _split_endpoint(endpoint)
        self._bucket = _normalize_bucket(bucket)
        if not access_key or not secret_key:
            raise StorageError(
                "S3 存储后端缺少凭据：请配置 STORAGE_S3_ACCESS_KEY / STORAGE_S3_SECRET_KEY",
                code=ErrorCode.VALIDATION_ERROR,
                status_code=422,
            )
        self._access_key = access_key
        self._secret_key = secret_key
        self._region = (region or "").strip() or "us-east-1"
        self._prefix = _normalize_prefix(prefix)
        self._path_style = bool(path_style)
        self._timeout = timeout
        # 测试注入 `httpx.MockTransport` 的接缝；生产为 None（真发请求）。
        self._transport = transport
        # 缓存目录必须是受控目录：缓存里的文件会被执行器当输入挂载。
        if cache_dir is None:
            self._cache_dir = Path(settings.artifact_dir).expanduser().resolve() / ".s3-cache"
        else:
            self._cache_dir = Path(cache_dir).expanduser().resolve()

    # ---- 命名空间操作 ----

    def write_bytes(self, key: str, data: bytes) -> None:
        relative = self._normalize(key)
        response = self._request("PUT", self._object_path(relative), body=data)
        self._check(response, op="PUT", key=relative, ok=_PUT_OK)

    def write_from(self, key: str, source: Path) -> None:
        # 一次读进内存再 PUT：Content-Length 必须与实际字节数严格一致。
        self.write_bytes(key, Path(source).read_bytes())

    def read_bytes(self, key: str) -> bytes:
        relative = self._normalize(key)
        response = self._request("GET", self._object_path(relative))
        if response.status_code == 404:
            raise StorageError(
                f"远端对象不存在：{relative}",
                code=ErrorCode.NOT_FOUND,
                status_code=404,
            )
        self._check(response, op="GET", key=relative, ok=_GET_OK)
        return response.content

    def exists(self, key: str) -> bool:
        relative = self._normalize(key)
        response = self._request("HEAD", self._object_path(relative))
        if response.status_code == 404:
            return False
        if response.status_code in {200, 204}:
            return True
        self._check(response, op="HEAD", key=relative, ok={200, 204})
        return False  # pragma: no cover —— `_check` 一定会抛

    def delete(self, key: str) -> None:
        relative = self._normalize(key)
        response = self._request("DELETE", self._object_path(relative))
        # 404 也成功：删除是幂等的（与本地实现一致）。
        self._check(response, op="DELETE", key=relative, ok=_DELETE_OK)

    def list_keys(self, prefix: str = "") -> list[str]:
        relative_prefix = self._normalize_prefix(prefix)
        object_prefix = self._object_key(relative_prefix)
        keys: list[str] = []
        token: str | None = None
        for _ in range(_LIST_PAGE_LIMIT):
            query: dict[str, str] = {"list-type": "2"}
            if object_prefix:
                query["prefix"] = object_prefix
            if token:
                query["continuation-token"] = token
            response = self._request("GET", self._bucket_path(), query=query)
            self._check(response, op="LIST", key=object_prefix or "/", ok={200})
            page_keys, token = _parse_list_page(response.content)
            for object_key in page_keys:
                if object_key.endswith("/"):
                    # 目录占位对象不是文件，与本地实现的 list_keys 对齐。
                    continue
                keys.append(self._relative_key(object_key))
            if not token:
                break
        return sorted(keys)

    def delete_prefix(self, prefix: str) -> None:
        relative_prefix = self._normalize_prefix(prefix)
        if not relative_prefix:
            # 空前缀等于「删掉整个桶前缀」——永远不做（与本地实现一致）。
            return
        for key in self.list_keys(relative_prefix):
            self.delete(key)
        # 目录占位对象也删掉，让远端布局与本地实现一样干净（不存在则 404 也算成功）。
        marker = self._object_key(f"{relative_prefix.rstrip('/')}/")
        response = self._request("DELETE", self._object_path_raw(marker))
        self._check(response, op="DELETE", key=relative_prefix, ok=_DELETE_OK)

    # ---- 宿主机出口 ----

    def materialize(self, key: str) -> Path:
        """下载到本地缓存，返回**真实存在**的宿主机路径（对象会变，每次都重下）。"""
        relative = self._normalize(key)
        payload = self.read_bytes(relative)
        target = self._cache_path(relative)
        self._atomic_write(target, payload)
        return target

    def root_path(self) -> Path | None:
        """对象存储的根是 URL，不是文件系统目录——诚实地说没有。"""
        return None

    def cache_dir(self) -> Path:
        """`materialize` 的本地缓存目录（协议之外，但调用方需要知道它在哪）。"""
        return self._cache_dir

    # ---- 内部：key ----

    def _normalize(self, key: str) -> str:
        relative = normalize_key(key)
        if relative is None:
            raise StorageKeyError(f"非法的存储 key：{key!r}")
        return relative

    def _normalize_prefix(self, prefix: str) -> str:
        if prefix == "":
            return ""
        return self._normalize(prefix)

    def _object_key(self, relative: str) -> str:
        if not relative:
            return self._prefix
        if not self._prefix:
            return relative
        return f"{self._prefix}/{relative}"

    def _relative_key(self, object_key: str) -> str:
        if self._prefix:
            prefix = f"{self._prefix}/"
            if object_key == self._prefix:
                return ""
            if object_key.startswith(prefix):
                return object_key[len(prefix) :]
        return object_key

    # ---- 内部：URL ----

    def _host(self) -> str:
        return self._netloc if self._path_style else f"{self._bucket}.{self._netloc}"

    def _origin(self) -> str:
        return f"{self._scheme}://{self._host()}"

    def _bucket_path(self) -> str:
        """桶的路径部分（未编码）。虚拟主机式下桶在域名里，这里可能是空串。"""
        if self._path_style:
            return f"{self._base_path}/{self._bucket}"
        return self._base_path

    def _object_path(self, relative: str) -> str:
        return self._object_path_raw(self._object_key(relative))

    def _object_path_raw(self, object_key: str) -> str:
        bucket_path = self._bucket_path()
        if not object_key:
            return bucket_path or "/"
        if not bucket_path:
            return f"/{object_key}"
        if bucket_path.endswith("/"):
            return f"{bucket_path}{object_key}"
        return f"{bucket_path}/{object_key}"

    # ---- 内部：请求与签名 ----

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> httpx.Response:
        payload = body or b""
        payload_hash = hashlib.sha256(payload).hexdigest()
        query = query or {}
        canonical_uri = _path_encode(path or "/")
        query_string = "&".join(f"{_uri_encode(k)}={_uri_encode(v)}" for k, v in sorted(query.items()))
        url = f"{self._origin()}{canonical_uri}"
        if query_string:
            url = f"{url}?{query_string}"
        amz_date = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        authorization = sign_v4(
            method=method,
            host=self._host(),
            canonical_uri=canonical_uri,
            query=query,
            payload_hash=payload_hash,
            access_key=self._access_key,
            secret_key=self._secret_key,
            region=self._region,
            amz_date=amz_date,
        )
        headers = {
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
            "Authorization": authorization,
        }
        with self._client() as client:
            return client.request(method, url, headers=headers, content=body)

    @contextmanager
    def _client(self) -> Iterator[httpx.Client]:
        timeout = httpx.Timeout(self._timeout, connect=_S3_CONNECT_TIMEOUT_SECONDS)
        # 重定向会把 PUT 改写成 GET，用一个 200 假装成功——比报错更难查。
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            transport=self._transport,
        ) as client:
            yield client

    # ---- 内部：缓存与错误 ----

    def _cache_path(self, relative: str) -> Path:
        digest = hashlib.sha256(relative.encode("utf-8")).hexdigest()
        suffix = PurePosixPath(relative).suffix
        if not _SAFE_SUFFIX.match(suffix):
            suffix = ""
        return self._cache_dir / f"{digest}{suffix}"

    def _atomic_write(self, target: Path, payload: bytes) -> None:
        """先写临时文件再 `os.replace`：不让执行器读到写了一半的内容。"""
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        temp = self._cache_dir / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        try:
            temp.write_bytes(payload)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

    def _check(
        self,
        response: httpx.Response,
        *,
        op: str,
        key: str,
        ok: set[int],
    ) -> None:
        status = response.status_code
        if status in ok:
            return
        if status in {401, 403}:
            raise StorageError(
                f"S3 {op} 认证失败（HTTP {status}）：检查 access key / secret / region / path style",
                code=ErrorCode.UNAUTHORIZED,
                status_code=502,
            )
        detail = response.text[:_ERROR_BODY_LIMIT].strip()
        suffix = f"：{detail}" if detail else ""
        raise StorageError(
            f"S3 {op} 失败（HTTP {status}）：{key}{suffix}",
            code=ErrorCode.INTERNAL_ERROR,
            status_code=502,
        )


# ---------------------------------------------------------------------------
# 解析与校验
# ---------------------------------------------------------------------------


def _parse_list_page(xml_bytes: bytes) -> tuple[list[str], str | None]:
    """解析 `ListObjectsV2` 响应，返回（key 列表, 下一页 token）。"""
    try:
        root = DefusedET.fromstring(xml_bytes)
    except Exception as exc:  # defusedxml 对实体/DTD 攻击抛的不是同一个异常
        raise StorageError(
            "S3 LIST 返回的不是合法 XML",
            code=ErrorCode.INTERNAL_ERROR,
            status_code=502,
        ) from exc
    keys = [node.text or "" for node in root.findall("s3:Contents/s3:Key", _S3_NS)]
    truncated = (root.findtext("s3:IsTruncated", default="false", namespaces=_S3_NS) or "").lower()
    token = root.findtext("s3:NextContinuationToken", default=None, namespaces=_S3_NS)
    if truncated == "true" and not token:
        raise StorageError(
            "S3 LIST 声明还有下一页但没给 continuation token",
            code=ErrorCode.INTERNAL_ERROR,
            status_code=502,
        )
    return keys, (token if truncated == "true" else None)


def _split_endpoint(raw: str) -> tuple[str, str, str]:
    """校验并拆分 endpoint，返回（scheme, netloc, base path）。"""
    url = (raw or "").strip()
    if not url:
        raise StorageError(
            "S3 存储后端缺少 STORAGE_S3_ENDPOINT 配置",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    parsed = urlsplit(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise StorageError(
            f"S3 endpoint 的协议必须是 http 或 https：{scheme!r}",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    if parsed.username or parsed.password:
        raise StorageError(
            "S3 endpoint 里不能带用户名密码：请用 STORAGE_S3_ACCESS_KEY / STORAGE_S3_SECRET_KEY",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    return scheme, parsed.netloc, parsed.path.rstrip("/")


def _normalize_bucket(raw: str) -> str:
    bucket = (raw or "").strip()
    if not bucket:
        raise StorageError(
            "S3 存储后端缺少 STORAGE_S3_BUCKET 配置",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    if "/" in bucket or any(ch.isspace() for ch in bucket):
        raise StorageError(
            f"S3 桶名不合法：{bucket!r}",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    return bucket


def _normalize_prefix(raw: str) -> str:
    prefix = (raw or "").strip().strip("/")
    if not prefix:
        return ""
    normalized = normalize_key(prefix)
    if normalized is None:
        raise StorageError(
            f"S3 key 前缀不合法：{raw!r}",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    return normalized
