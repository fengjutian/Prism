"""存储后端抽象。

产物落盘、技能资源落盘都走 `StorageBackend` 协议；具体实现（本地文件系统、
WebDAV 远端）在 `local.py` 与 `webdav.py`，注册表在 `registry.py`，key 的安全
归一化在 `keys.py`。

**边界说明。** 知识库索引的原件暂存区（`app/services/knowledge_base/index_jobs.py`）
**刻意留在本地**：它是「上传原件的临时存放处」，处理完即删、还有 24 小时孤儿
清理，放到远端存储既没意义（对象存储的删除也不是即时的），又会让暂存区的
生命周期依赖远端配额。真正需要长期留存的东西（产物、技能资源）才走协议。
"""

from app.services.storage.base import StorageBackend, StorageError, StorageKeyError
from app.services.storage.keys import normalize_key, safe_relative_path
from app.services.storage.local import LocalStorageBackend
from app.services.storage.registry import (
    available_storage_backends,
    get_storage_backend,
    register_storage_backend,
)
from app.services.storage.s3 import S3StorageBackend
from app.services.storage.webdav import WebDavStorageBackend

__all__ = [
    "LocalStorageBackend",
    "S3StorageBackend",
    "StorageBackend",
    "StorageError",
    "StorageKeyError",
    "WebDavStorageBackend",
    "available_storage_backends",
    "get_storage_backend",
    "normalize_key",
    "register_storage_backend",
    "safe_relative_path",
]
