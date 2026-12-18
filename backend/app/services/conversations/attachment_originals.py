"""聊天附件原始文件的保留、读取与清理。

与知识库原件同一套 ``StorageBackend`` 协议，key 以 ``chat/`` 开头，与知识库的
``knowledge/``、产物的 ``<tenant>/<conversation>/...`` 命名空间分开。

key 不含用户提供的文件名，只由消息附件 id 与内容摘要组成：中文名、空格、引号
和超长名字都不会进路径；展示名仍存在 ``message_attachments.filename``。
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import MessageAttachment
from app.services.storage import StorageBackend, get_storage_backend

logger = logging.getLogger(__name__)

_KEY_ROOT = "chat"
_MAX_SUFFIX = 16


def enabled() -> bool:
    return bool(getattr(settings, "chat_attachment_keep_originals", True))


def _suffix(filename: str) -> str:
    raw = Path(filename).suffix.lower()
    if raw and len(raw) <= _MAX_SUFFIX and raw[1:].isalnum():
        return raw
    return ""


def key_for(attachment: MessageAttachment, filename: str, content_hash: str) -> str:
    return (
        f"{_KEY_ROOT}/{attachment.tenant_id}/{attachment.conversation_id}/{attachment.id}/"
        f"{content_hash[:16]}{_suffix(filename)}"
    )


def store(
    attachment: MessageAttachment,
    data: bytes,
    filename: str,
    *,
    content_type: str = "",
) -> None:
    """把上传时的原始字节写入存储；关闭开关时保持旧行为（只存文本）。"""
    if not enabled():
        return
    backend = get_storage_backend()
    delete(attachment, backend=backend)
    digest = hashlib.sha256(data).hexdigest()
    key = key_for(attachment, filename, digest)
    backend.write_bytes(key, data)
    attachment.original_key = key
    attachment.original_sha256 = digest
    attachment.content_type = content_type


def read(attachment: MessageAttachment, *, backend: StorageBackend | None = None) -> bytes:
    if not attachment.original_key:
        raise FileNotFoundError(attachment.id)
    return (backend or get_storage_backend()).read_bytes(attachment.original_key)


def materialize(attachment: MessageAttachment, *, backend: StorageBackend | None = None) -> Path:
    if not attachment.original_key:
        raise FileNotFoundError(attachment.id)
    return (backend or get_storage_backend()).materialize(attachment.original_key)


def delete(attachment: MessageAttachment, *, backend: StorageBackend | None = None) -> None:
    """清空字段并删除存储对象；清理失败不阻断调用方。"""
    key = attachment.original_key
    attachment.original_key = ""
    attachment.original_sha256 = ""
    if not key:
        return
    try:
        (backend or get_storage_backend()).delete(key)
    except Exception as exc:  # noqa: BLE001 - 清理失败保留 key 之外的信息，不阻断事务
        logger.warning(
            "Chat attachment original cleanup failed; stored object may remain",
            extra={"fields": {"attachment_id": attachment.id, "error_type": type(exc).__name__}},
        )


def delete_for_conversation(db: Session, conversation_id: str) -> int:
    """删会话前清掉它所有附件的原件对象；行由会话/消息级联删除。"""
    rows = list(
        db.scalars(
            select(MessageAttachment).where(MessageAttachment.conversation_id == conversation_id)
        ).all()
    )
    for row in rows:
        delete(row)
    return len(rows)
