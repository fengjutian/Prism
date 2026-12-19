"""知识库原件的保留、读取与清理。

## 为什么单独一层

上传路径有三条（新建文档、替换文档、本地目录同步），删除路径有两条（删文档、
删知识库——后者逐篇调 `delete_document`）。如果「要不要存原件、存到哪、删的时候
怎么清」写在每个入口里，五处必然分叉：一处忘了删就是永久泄漏，一处忘了存就是
「打开文档却说没有原件」。

所以这里只暴露四个动作：`enabled` / `store` / `read` / `delete`。

## 存在哪

走 `StorageBackend` 协议（与产物、技能包同一套），key：

```text
knowledge/<tenant_id>/<knowledge_base_id>/<document_id>/<sha256 前 16 位><扩展名>
```

**文件名不进 key**：上传名可能含空格、中文、引号，而 key 要能安全地过
`normalize_key`；展示用的名字存在 `original_name` 列里。同一个 sha256 覆盖写，
重复上传同一份文件不会堆积。

## 与暂存区的关系

`index_jobs.staging_root()` 是**索引期间的临时区**（处理完就删、24h 孤儿清理）。
原件是**长期保留**的，两者不能共用目录：暂存区被清理时不能把原件一起带走。
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from app.core.config import settings
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.services.storage import StorageBackend, get_storage_backend

logger = logging.getLogger(__name__)

# key 的顶层命名空间：与产物的 `<tenant>/<conversation>/<invocation>/...` 区分开。
_KEY_ROOT = "knowledge"

# 扩展名白名单：只留「像扩展名」的片段，其余一律不带后缀。
_MAX_SUFFIX = 16


def enabled() -> bool:
    """当前是否保留原件（开关关闭时所有写路径都是空操作）。"""
    return bool(getattr(settings, "knowledge_keep_originals", False))


def enabled_for(base: KnowledgeBase | None) -> bool:
    """库级配置优先；未设置（None）时沿用全局开关。"""
    if base is not None and base.keep_originals is not None:
        return bool(base.keep_originals)
    return enabled()


def key_for(document: KnowledgeDocument, filename: str, content_hash: str) -> str:
    """算出一个文档的原件 key（同一内容重复上传会写到同一个 key）。"""
    suffix = ""
    raw_suffix = Path(filename).suffix.lower()
    if raw_suffix and len(raw_suffix) <= _MAX_SUFFIX and raw_suffix[1:].isalnum():
        suffix = raw_suffix
    return (
        f"{_KEY_ROOT}/{document.tenant_id}/{document.knowledge_base_id}/{document.id}/{content_hash[:16]}{suffix}"
    )


def digest(filename: str, data: bytes) -> str:
    """原件摘要：内容 + 文件名。改名会被当成另一份原件（重名不覆盖别人的内容）。"""
    hasher = hashlib.sha256()
    hasher.update(filename.encode("utf-8"))
    hasher.update(b"\0")
    hasher.update(data)
    return hasher.hexdigest()


def store(
    document: KnowledgeDocument,
    filename: str,
    data: bytes,
    *,
    keep: bool | None = None,
) -> None:
    """把原件写进存储后端，并把四个字段记到文档上。

    先删旧原件再写新的：同一文档换了文件时，旧 key 可能不同（内容变了），
    留着就是一份不会被任何地方引用的孤儿。`keep` 显式给出时覆盖全局开关
    （供调用方传入库级 `keep_originals`）。
    """
    if keep is False or (keep is None and not enabled()):
        return
    backend = get_storage_backend()
    delete(document, backend=backend)
    key = key_for(document, filename, hashlib.sha256(data).hexdigest())
    backend.write_bytes(key, data)
    document.original_key = key
    document.original_name = filename
    document.original_size = len(data)
    document.original_sha256 = digest(filename, data)


def read(document: KnowledgeDocument, *, backend: StorageBackend | None = None) -> bytes:
    """读出原件字节；没有保留时抛 `FileNotFoundError`（由 API 层翻成 404）。"""
    if not document.original_key:
        raise FileNotFoundError(document.id)
    return (backend or get_storage_backend()).read_bytes(document.original_key)


def materialize(document: KnowledgeDocument, *, backend: StorageBackend | None = None) -> Path:
    """拿到原件在宿主机上的真实路径（交给 `FileResponse`）。"""
    if not document.original_key:
        raise FileNotFoundError(document.id)
    return (backend or get_storage_backend()).materialize(document.original_key)


def delete(document: KnowledgeDocument, *, backend: StorageBackend | None = None) -> None:
    """删掉原件并清空字段。

    **不抛错**：删除是清理动作，存储后端短暂不可用不应让「删文档」失败——
    那会让用户卡在「删不掉」的状态里。孤儿原件由运维按 key 前缀清理。
    但字段要清空，避免留下一个指向已删对象的 key。
    """
    key = document.original_key
    document.original_key = ""
    document.original_name = ""
    document.original_size = 0
    document.original_sha256 = ""
    if not key:
        return
    try:
        (backend or get_storage_backend()).delete(key)
    except Exception as exc:  # noqa: BLE001 - 清理失败不阻断调用方
        logger.warning(
            "Original document cleanup failed; stored object may remain",
            extra={"fields": {"document_id": document.id, "error_type": type(exc).__name__}},
        )
