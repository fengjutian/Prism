"""备份的落盘与远端镜像。

**为什么单独一层。** `services/backup.py` 负责「备份里装什么」（导出 / 导入的
语义），这一层负责「备份放哪、怎么写、留几份」。两件事的边界不一样：拆开之后
自动调度只要调一个函数，不必关心存储细节；反过来，改存储策略也不会碰到
备份内容的语义。

**远端镜像复用 StorageBackend，不新写客户端。** `services/storage/` 里已经有
`LocalStorageBackend`、`WebDavStorageBackend` 与 S3 兼容的 `S3StorageBackend`：
把 `STORAGE_BACKEND` 切成 `webdav` / `s3`，备份就落到对应远端。key 校验、逐级
MKCOL（WebDAV）、幂等删除这些协议细节全部沿用既有实现——远端镜像不该有第二套
路径拼接规则。

**体积：不把整份 payload 读进内存再写。** JSON **流式序列化到暂存文件**，
再交给 `StorageBackend.write_from` 交出去。备份包几十 MB 时，内存里不会出现
「整份 bytes + 整份 str」两份拷贝。读回来时走 `materialize` 拿宿主机上的
真实路径，再用 `json.load` 解析，同样不先攒一整个 bytes。

**key 命名。** `backups/<租户>/<时间戳>.json`。时间戳是 UTC、紧凑、无分隔符
（`20261203T054012123456`），**字典序 == 时间序**——保留份数直接按 key 排序
就等于按时间排序，不需要再解析一遍。
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import ErrorCode
from app.services.backup import crypto as backup_crypto
from app.services.storage import StorageBackend, StorageError

logger = logging.getLogger(__name__)

# 备份在存储里的顶层目录。
BACKUP_ROOT = "backups"

# key 里的时间戳格式：UTC、紧凑、无分隔符——字典序 == 时间序。
TIMESTAMP_FORMAT = "%Y%m%dT%H%M%S%f"

# 租户 id 里允许出现在 key 中的字符，其余一律换成 "_"。
# 刻意**不含 "."**："." 与 ".." 会被存储层判成目录穿越，宁可换成下划线。
_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9_-]")


def as_utc(value: datetime) -> datetime:
    """把时间统一成 UTC 感知时间。

    SQLite 读回来的 datetime 是 **naive** 的（存进去的是 UTC，读出来没有时区
    标记），直接跟 `now_utc()` 比会抛 TypeError。比较前一律先过这个函数。
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def safe_segment(raw: str) -> str:
    """把任意字符串压成能安全放进存储 key 的一段。"""
    cleaned = _SAFE_SEGMENT.sub("_", (raw or "").strip())
    return cleaned or "_"


def backup_prefix(tenant_id: str) -> str:
    """某个租户的备份目录前缀。"""
    return f"{BACKUP_ROOT}/{safe_segment(tenant_id)}"


def backup_key(tenant_id: str, moment: datetime) -> str:
    """备份对象的 key：`backups/<租户>/<时间戳>.json`。"""
    stamp = as_utc(moment).strftime(TIMESTAMP_FORMAT)
    return f"{backup_prefix(tenant_id)}/{stamp}.json"


def parse_backup_key(key: str) -> tuple[str, datetime | None]:
    """把 key 拆成 (租户段, 时间戳)；时间戳解析不出来时第二项是 None。"""
    parts = key.split("/")
    if len(parts) != 3 or parts[0] != BACKUP_ROOT:
        return "", None
    stem = parts[2]
    if stem.endswith(".json"):
        stem = stem[: -len(".json")]
    try:
        stamp = datetime.strptime(stem, TIMESTAMP_FORMAT)
    except ValueError:
        return parts[1], None
    return parts[1], stamp.replace(tzinfo=UTC)


def _sort_key(key: str) -> tuple[datetime, str]:
    """排序用：先按时间戳，再按 key 本身（时间戳相同时保证顺序稳定）。"""
    _, stamp = parse_backup_key(key)
    return (stamp or datetime.min.replace(tzinfo=UTC), key)


def list_backup_keys(backend: StorageBackend, tenant_id: str) -> list[str]:
    """列出某个租户在存储里的备份对象，**新的在前**。"""
    prefix = backup_prefix(tenant_id)
    keys = [key for key in backend.list_keys(prefix) if key.startswith(f"{prefix}/")]
    return sorted(keys, key=_sort_key, reverse=True)


def write_backup(
    backend: StorageBackend,
    tenant_id: str,
    payload: dict[str, Any],
    moment: datetime,
) -> tuple[str, int]:
    """把备份 payload 写到存储，返回 `(key, 字节数)`。

    **流式落盘**：JSON 边序列化边写进暂存文件，再交给 `StorageBackend.write_from`
    交出去——不会先在内存里攒一整份 JSON 字符串。
    """
    key = backup_key(tenant_id, moment)
    with tempfile.TemporaryDirectory(prefix="backup-staging-") as staging:
        staged = Path(staging) / "backup.json"
        if settings.backup_encryption_key:
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            staged.write_bytes(backup_crypto.encrypt(raw, settings.backup_encryption_key))
        else:
            with staged.open("w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
        size = staged.stat().st_size
        backend.write_from(key, staged)
    return key, size


def read_backup(backend: StorageBackend, key: str) -> dict[str, Any]:
    """从存储里读回一份备份。

    走 `materialize` 拿宿主机上的真实路径再解析：远端后端会先把对象下载到
    受控缓存目录，本地后端直接就是那个文件。
    """
    if not backend.exists(key):
        raise StorageError(
            f"备份对象不存在：{key}",
            code=ErrorCode.NOT_FOUND,
            status_code=404,
        )
    path = Path(backend.materialize(key))
    raw = path.read_bytes()
    if raw.startswith(backup_crypto.MAGIC):
        if not settings.backup_encryption_key:
            raise StorageError(
                "备份已加密，但当前未配置 BACKUP_ENCRYPTION_KEY",
                code=ErrorCode.INTERNAL_ERROR,
                status_code=503,
            )
        raw = backup_crypto.decrypt(raw, settings.backup_encryption_key)
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StorageError(
            f"备份对象不是合法的备份文件：{key}",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        ) from exc
    if not isinstance(payload, dict):
        raise StorageError(
            f"备份对象不是合法的备份文件：{key}",
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
        )
    return payload


def prune_backups(backend: StorageBackend, tenant_id: str, keep: int) -> list[str]:
    """按时间戳保留最近 `keep` 份备份，删掉更旧的。返回**实际删掉**的 key。

    `keep <= 0` 表示**不淘汰**（保留全部）——「不限份数」比「删光」安全。
    删除失败只记日志不抛：淘汰是 housekeeping，不该让一次成功的备份变成失败。
    """
    if keep <= 0:
        return []
    keys = list_backup_keys(backend, tenant_id)
    removed: list[str] = []
    for key in keys[keep:]:
        try:
            backend.delete(key)
        except Exception:
            logger.exception("删除旧备份失败", extra={"fields": {"key": key}})
            continue
        removed.append(key)
    return removed
