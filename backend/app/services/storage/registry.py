"""存储后端的可插拔注册表。

**为什么每次都重新构造后端。** 测试与部署随时会改配置
（`monkeypatch.setattr(settings, "artifact_dir", ...)` 就是这么用的）。
如果这里在 import 时把后端缓存下来，改了配置就「看起来没生效」——那是最难查
的一类 bug。所以 `get_storage_backend()` 每次调用都重新读配置、重新构造。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.storage.base import StorageBackend, StorageError
from app.services.storage.local import LocalStorageBackend
from app.services.storage.s3 import S3StorageBackend
from app.services.storage.webdav import WebDavStorageBackend

_FACTORIES: dict[str, Callable[[], StorageBackend]] = {}


def register_storage_backend(name: str, factory: Callable[[], StorageBackend]) -> None:
    """注册（或覆盖）一个存储后端。"""
    key = (name or "").strip()
    if not key:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "存储后端名不能为空",
            status_code=422,
        )
    _FACTORIES[key] = factory


def available_storage_backends() -> list[str]:
    """当前注册了哪些存储后端。"""
    return sorted(_FACTORIES)


def workspace_storage(name: str) -> StorageBackend:
    """Resolve a workspace store without changing the artifact backend."""
    if name not in _FACTORIES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "未注册的工作区存储后端", status_code=422)
    return _FACTORIES[name]()


def get_storage_backend() -> StorageBackend:
    """按配置取当前生效的存储后端。

    **每次都重新构造**：配置随时可能变（测试改 `artifact_dir`，部署改
    `storage_backend`），缓存下来的后端会让改动看起来「没生效」。
    """
    name = (settings.storage_backend or "").strip()
    factory = _FACTORIES.get(name)
    if factory is None:
        available = ", ".join(available_storage_backends()) or "无"
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"未知的存储后端：{name!r}（可用：{available}）",
            status_code=422,
        )
    return factory()


def _local_storage_backend() -> StorageBackend:
    """本地后端：根目录跟着 `settings.artifact_dir` 走。

    根目录的算法与 `app.services.artifacts.service.artifact_root()` 一致
    （`expanduser().resolve()`）——两处必须指向同一个目录，否则技能资源的
    越界校验和实际落盘位置会对不上。
    """
    return LocalStorageBackend(Path(settings.artifact_dir))


def _webdav_storage_backend() -> StorageBackend:
    """WebDAV 后端：地址与凭据只来自运维环境变量。

    URL 留空就是**没配**，必须明确报错——静默退回到本地后端会让运维以为东西
    已经存到远端了，实际上全落到了本机。
    """
    url = (settings.storage_webdav_url or "").strip()
    if not url:
        raise StorageError(
            "WebDAV 存储后端缺少 STORAGE_WEBDAV_URL 配置",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    cache_dir = (settings.storage_webdav_cache_dir or "").strip()
    return WebDavStorageBackend(
        url,
        username=(settings.storage_webdav_username or ""),
        password=(settings.storage_webdav_password or ""),
        # 留空时由后端自己落到 <artifact_dir>/.webdav-cache。
        cache_dir=cache_dir or None,
    )


def _s3_storage_backend() -> StorageBackend:
    """S3 兼容后端：endpoint / 桶 / 凭据只来自运维环境变量。

    与 WebDAV 同一原则：**没配必须报错**，不能静默退回本地——那会让运维以为
    东西已经在对象存储里，实际全落到了本机磁盘。
    """
    endpoint = (settings.storage_s3_endpoint or "").strip()
    bucket = (settings.storage_s3_bucket or "").strip()
    if not endpoint or not bucket:
        raise StorageError(
            "S3 存储后端缺少 STORAGE_S3_ENDPOINT / STORAGE_S3_BUCKET 配置",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    cache_dir = (settings.storage_s3_cache_dir or "").strip()
    return S3StorageBackend(
        endpoint,
        bucket,
        access_key=(settings.storage_s3_access_key or "").strip(),
        secret_key=(settings.storage_s3_secret_key or "").strip(),
        region=(settings.storage_s3_region or "").strip() or "us-east-1",
        prefix=(settings.storage_s3_prefix or "").strip(),
        path_style=bool(settings.storage_s3_path_style),
        # 留空时由后端自己落到 <artifact_dir>/.s3-cache。
        cache_dir=cache_dir or None,
    )


# local 必须在启动时就注册好：默认配置就是它。
register_storage_backend("local", _local_storage_backend)
# webdav 同理：注册在启动时，但**构造**时才读配置，改了环境变量立刻生效。
register_storage_backend("webdav", _webdav_storage_backend)
# s3：AWS S3、MinIO、阿里云 OSS、火山 TOS 都走这一个实现（S3 兼容端点）。
register_storage_backend("s3", _s3_storage_backend)
