"""WebDAV 远端存储后端。

**为什么是 WebDAV 而不是 S3。** S3 要 SigV4 签名（自己实现或引 boto3），CI 里
也验不了；WebDAV 就是普通 HTTP（`PUT` / `GET` / `DELETE` / `HEAD` / `PROPFIND` /
`MKCOL`），用仓库里已有的 `httpx` 就能实现，不引新依赖，还能在测试里起一个本地
假服务器把整条链路验完。

**远端对象没有本地路径，而 `materialize` 是必须的出口。** 产物下载要把它交给
`FileResponse`，输入挂载要把它交给 Rust 执行器，两者都要求宿主机上的真实路径。
远端对象做不到这一点，只能**先落到本地缓存**再交出去：

- 缓存文件名是 `sha256(key)`（带原扩展名），落在受控的缓存目录里；
- 每次 `materialize` 都**重新下载并原子覆盖**（先写临时文件再 `os.replace`）——
  远端对象会变，只缓存一次会把旧内容当成新的交给执行器；
- 缓存目录不能用系统临时目录：缓存里的文件会被执行器当作输入挂载（只读），它必须
  活到执行结束，不能被清理任务扫掉。默认 `<artifact_dir>/.webdav-cache`，
  可用 `STORAGE_WEBDAV_CACHE_DIR` 换到别的受控目录。

**`root_path()` 诚实地返回 `None`。** WebDAV 的「根」是一个 URL，不是文件系统目录，
编一个假的路径出来只会让调用方在别处炸掉。缓存目录用 `cache_dir()` 单独暴露。

**超时用模块常量，不复用 MCP 的。** `mcp_timeout_seconds` 是「一次工具调用的
预算」，语义完全不同；WebDAV 的往返是存储 I/O，局域网 / VPN 上 30 秒足够覆盖一次
大文件 PUT，连接建立单独给 10 秒（连不上要早点失败，不要占满整个预算）。

**认证走 Basic。** 配置里只有用户名与密码两项，凭据放在 `Authorization` 头里，
**不允许**写进 URL（URL 会进日志）。
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit

import httpx

from app.core.config import settings
from app.core.errors import ErrorCode
from app.services.storage.base import StorageError, StorageKeyError
from app.services.storage.keys import normalize_key

# ---- 超时 ----
# 不用 MCP 那个超时配置：它是「工具调用的预算」，与存储 I/O 无关。
_WEBDAV_TIMEOUT_SECONDS = 30.0
_WEBDAV_CONNECT_TIMEOUT_SECONDS = 10.0

# PROPFIND 请求体：只要 resourcetype（用来认目录）与 getcontentlength。
_PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:"><d:prop>'
    "<d:resourcetype/><d:getcontentlength/>"
    "</d:prop></d:propfind>"
)

_DAV_NS = {"D": "DAV:"}

# 各操作的成功状态码。
_PUT_OK = {200, 201, 204}
_HEAD_OK = {200, 201, 204}
# 404 也算成功：删除是幂等的（与本地实现一致）。
_DELETE_OK = {200, 204, 404}
# 405 = 目录已存在，MKCOL 幂等。
_MKCOL_OK = {200, 201, 204, 405}

# 缓存文件名的后缀：只保留「像扩展名」的片段，免得 key 里的怪字符拼进文件名。
_SAFE_SUFFIX = re.compile(r"^\.[A-Za-z0-9]{1,16}$")

# 远端错误体最多回显多少字符：够看出问题，又不至于把整个响应塞进错误消息。
_ERROR_BODY_LIMIT = 200


class WebDavStorageBackend:
    """把 key 映射到 WebDAV 集合里的远端对象。

    key 是相对 POSIX 路径，落在 `{base}/{key}`；校验走 `normalize_key`
    （底层就是 `safe_relative_path`），不在这里另写一套路径规则。
    """

    def __init__(
        self,
        base_url: str,
        *,
        username: str = "",
        password: str = "",
        cache_dir: Path | str | None = None,
        timeout: float = _WEBDAV_TIMEOUT_SECONDS,
    ) -> None:
        self._base_url = _normalize_base_url(base_url)
        self._base_path = urlsplit(self._base_url).path.rstrip("/")
        self._auth = httpx.BasicAuth(username, password) if (username or password) else None
        self._timeout = timeout
        # 缓存目录：显式给的用它，没给就落在 <artifact_dir>/.webdav-cache。
        # 必须是受控目录——缓存里的文件会被执行器当输入挂载。
        if cache_dir is None:
            self._cache_dir = (
                Path(settings.artifact_dir).expanduser().resolve() / ".webdav-cache"
            )
        else:
            self._cache_dir = Path(cache_dir).expanduser().resolve()

    # ---- 命名空间操作 ----

    def write_bytes(self, key: str, data: bytes) -> None:
        relative = self._normalize(key)
        with self._client() as client:
            self._ensure_collections(client, relative)
            response = client.put(self._object_url(relative), content=data)
        self._check(response, op="PUT", key=relative, ok=_PUT_OK)

    def write_from(self, key: str, source: Path) -> None:
        relative = self._normalize(key)
        # 只复制内容，不复制权限位（与 `shutil.copyfile` 一致）。
        # 一次读进内存再 PUT：Content-Length 必须与实际字节数严格一致，
        # 流式上传遇到「文件边写边变大」会让请求体与声明的长度对不上。
        payload = Path(source).read_bytes()
        self.write_bytes(relative, payload)

    def read_bytes(self, key: str) -> bytes:
        relative = self._normalize(key)
        with self._client() as client:
            response = client.get(self._object_url(relative))
        if response.status_code == 404:
            raise StorageError(
                f"远端对象不存在：{relative}",
                code=ErrorCode.NOT_FOUND,
                status_code=404,
            )
        self._check(response, op="GET", key=relative, ok={200})
        return response.content

    def exists(self, key: str) -> bool:
        relative = self._normalize(key)
        with self._client() as client:
            response = client.head(self._object_url(relative))
        if response.status_code == 404:
            return False
        if response.status_code in _HEAD_OK:
            return True
        self._check(response, op="HEAD", key=relative, ok=_HEAD_OK)
        return False  # pragma: no cover —— `_check` 一定会抛

    def delete(self, key: str) -> None:
        relative = self._normalize(key)
        with self._client() as client:
            response = client.delete(self._object_url(relative))
        # 404 视为成功：删除是幂等的（与本地实现一致）。
        self._check(response, op="DELETE", key=relative, ok=_DELETE_OK)

    def list_keys(self, prefix: str = "") -> list[str]:
        relative_prefix = self._normalize_prefix(prefix)
        keys: list[str] = []
        with self._client() as client:
            self._collect(client, relative_prefix, keys, set())
        return sorted(keys)

    def delete_prefix(self, prefix: str) -> None:
        relative_prefix = self._normalize_prefix(prefix)
        if not relative_prefix:
            # 空前缀等于「删掉整个远端根」——永远不做（与本地实现一致）。
            return
        with self._client() as client:
            keys: list[str] = []
            is_collection = self._collect(client, relative_prefix, keys, set())
            for key in keys:
                response = client.delete(self._object_url(key))
                self._check(response, op="DELETE", key=key, ok=_DELETE_OK)
            # 前缀本身是目录时也一并删掉，让远端布局与本地实现一样干净。
            # 前缀是文件时不动它——本地实现对文件前缀也是空操作。
            if is_collection:
                response = client.delete(self._collection_url(relative_prefix))
                self._check(response, op="DELETE", key=relative_prefix, ok=_DELETE_OK)

    # ---- 宿主机出口 ----

    def materialize(self, key: str) -> Path:
        """把远端对象下载到本地缓存，返回**真实存在**的宿主机路径。

        每次调用都重新下载并覆盖：远端对象会变，缓存只放一份旧内容就等于
        把过期数据交给执行器。
        """
        relative = self._normalize(key)
        payload = self.read_bytes(relative)
        target = self._cache_path(relative)
        self._atomic_write(target, payload)
        return target

    def root_path(self) -> Path | None:
        """WebDAV 的根是 URL，不是文件系统目录——诚实地说没有。"""
        return None

    def cache_dir(self) -> Path:
        """`materialize` 的本地缓存目录（协议之外，但调用方需要知道它在哪）。"""
        return self._cache_dir

    # ---- 内部 ----

    def _normalize(self, key: str) -> str:
        relative = normalize_key(key)
        if relative is None:
            raise StorageKeyError(f"非法的存储 key：{key!r}")
        return relative

    def _normalize_prefix(self, prefix: str) -> str:
        # 只有**空串**才是「列出全部」；空白串是非法前缀（与本地实现一致）。
        if prefix == "":
            return ""
        return self._normalize(prefix)

    def _object_url(self, relative: str) -> str:
        if not relative:
            return self._base_url
        quoted = "/".join(quote(part, safe="") for part in relative.split("/"))
        return f"{self._base_url}{quoted}"

    def _collection_url(self, relative: str) -> str:
        return f"{self._object_url(relative)}/"

    @contextmanager
    def _client(self) -> Iterator[httpx.Client]:
        timeout = httpx.Timeout(self._timeout, connect=_WEBDAV_CONNECT_TIMEOUT_SECONDS)
        # `follow_redirects=False`：重定向会把 PUT / PROPFIND 改写成 GET，
        # 用一个 200 假装成功——那比报错更难查。
        with httpx.Client(timeout=timeout, auth=self._auth, follow_redirects=False) as client:
            yield client

    def _ensure_collections(self, client: httpx.Client, relative: str) -> None:
        """把 key 的每一级父目录建出来（`MKCOL` 自顶向下）。"""
        parts = relative.split("/")[:-1]
        for index in range(1, len(parts) + 1):
            collection = "/".join(parts[:index])
            try:
                response = client.request("MKCOL", self._collection_url(collection))
            except httpx.HTTPError as exc:
                raise StorageError(
                    f"WebDAV MKCOL 失败：{exc}",
                    code=ErrorCode.INTERNAL_ERROR,
                    status_code=502,
                ) from exc
            # 405 = 已存在（幂等）；其余非成功状态是真失败。
            self._check(response, op="MKCOL", key=collection, ok=_MKCOL_OK)

    def _collect(
        self,
        client: httpx.Client,
        relative_dir: str,
        keys: list[str],
        visited: set[str],
    ) -> bool:
        """递归收集一个目录下的所有 key，返回这个前缀**本身是不是目录**。

        用 `Depth: 1` 逐层下钻，而不是 `Depth: infinity`——很多服务器直接拒绝
        无限深度的 PROPFIND，而且它一次要遍历整棵树，代价不可控。
        """
        if relative_dir in visited:
            return False
        visited.add(relative_dir)
        url = self._collection_url(relative_dir) if relative_dir else self._base_url
        try:
            response = client.request(
                "PROPFIND",
                url,
                headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
                content=_PROPFIND_BODY,
            )
        except httpx.HTTPError as exc:
            raise StorageError(
                f"WebDAV PROPFIND 失败：{exc}",
                code=ErrorCode.INTERNAL_ERROR,
                status_code=502,
            ) from exc
        if response.status_code == 404:
            # 前缀不存在：与本地实现一样，返回空列表而不是报错。
            return False
        self._check(response, op="PROPFIND", key=relative_dir, ok={200, 207})
        is_collection = False
        for href, entry_is_collection in _parse_multistatus(response.text):
            key = self._relative_key(href)
            if key is None:
                # 不是本目录下的东西。
                continue
            if key == relative_dir:
                # 就是这个前缀自己：记下它是目录还是文件。
                is_collection = entry_is_collection
                continue
            if entry_is_collection:
                self._collect(client, key, keys, visited)
            else:
                keys.append(key)
        return is_collection

    def _relative_key(self, href: str) -> str | None:
        """把 `PROPFIND` 返回的 href 换算成相对存储根的 key。"""
        raw = href.strip()
        if not raw:
            return None
        path = urlsplit(raw).path if "://" in raw else raw
        path = unquote(path)
        base = self._base_path
        if base:
            if path.rstrip("/") == base:
                return ""
            if not path.startswith(f"{base}/"):
                return None
            path = path[len(base) + 1 :]
        relative = normalize_key(path)
        return relative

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
        """把远端的状态码翻成 `StorageError`（在 `ok` 里就算成功）。"""
        status = response.status_code
        if status in ok:
            return
        if status in {401, 403}:
            raise StorageError(
                f"WebDAV {op} 认证失败（HTTP {status}）：检查用户名与密码",
                code=ErrorCode.UNAUTHORIZED,
                status_code=502,
            )
        detail = response.text[:_ERROR_BODY_LIMIT].strip()
        suffix = f"：{detail}" if detail else ""
        raise StorageError(
            f"WebDAV {op} 失败（HTTP {status}）：{key}{suffix}",
            code=ErrorCode.INTERNAL_ERROR,
            status_code=502,
        )


def _normalize_base_url(raw: str) -> str:
    """校验并规整根 URL：必须是 http(s)，且不带 userinfo。"""
    url = (raw or "").strip()
    if not url:
        raise StorageError(
            "WebDAV 存储后端缺少 STORAGE_WEBDAV_URL 配置",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    parsed = urlsplit(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise StorageError(
            f"WebDAV 根 URL 的协议必须是 http 或 https：{scheme!r}",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    if parsed.username or parsed.password:
        raise StorageError(
            "WebDAV 根 URL 里不能带用户名密码：请用 STORAGE_WEBDAV_USERNAME / "
            "STORAGE_WEBDAV_PASSWORD 配置凭据",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    path = parsed.path.rstrip("/")
    return f"{scheme}://{parsed.netloc}{path}/"


def _parse_multistatus(xml_text: str) -> list[tuple[str, bool]]:
    """解析 `207 Multi-Status`，返回 `[(href, 是否是目录), ...]`。"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise StorageError(
            "WebDAV PROPFIND 返回的不是合法的 Multi-Status XML",
            code=ErrorCode.INTERNAL_ERROR,
            status_code=502,
        ) from exc
    entries: list[tuple[str, bool]] = []
    for node in root.findall("D:response", _DAV_NS):
        href_node = node.find("D:href", _DAV_NS)
        if href_node is None or not href_node.text:
            continue
        href = href_node.text.strip()
        resourcetype = node.find("D:propstat/D:prop/D:resourcetype", _DAV_NS)
        if resourcetype is None:
            resourcetype = node.find(".//D:resourcetype", _DAV_NS)
        is_collection = resourcetype is not None and (
            resourcetype.find("D:collection", _DAV_NS) is not None
        )
        if not is_collection:
            # 有些服务器不给 resourcetype，只在 href 末尾留一个 "/"。
            is_collection = href.endswith("/")
        entries.append((href, is_collection))
    return entries
