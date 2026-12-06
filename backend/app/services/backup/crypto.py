"""备份文件的静态加密（P2）。

只做一件事：把已经序列化好的备份 JSON 字节加密封装。格式：

    PRISM-BACKUP-1\n + base64(nonce).base64(ciphertext)

AAD 绑定 magic，防止把密文当普通 JSON 解析；没有配置
`BACKUP_ENCRYPTION_KEY` 时调用方完全不经过这里，备份保持原有明文格式。
"""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.errors import AppError, ErrorCode

MAGIC = b"PRISM-BACKUP-1\n"


def _key(raw: str) -> bytes:
    try:
        key = base64.b64decode((raw or "").strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "BACKUP_ENCRYPTION_KEY 不是合法 base64",
            status_code=503,
        ) from exc
    if len(key) != 32:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "BACKUP_ENCRYPTION_KEY 解码后必须是 32 字节",
            status_code=503,
        )
    return key


def encrypt(data: bytes, key: str) -> bytes:
    nonce = os.urandom(12)
    sealed = AESGCM(_key(key)).encrypt(nonce, data, MAGIC)
    return MAGIC + base64.b64encode(nonce) + b"." + base64.b64encode(sealed)


def decrypt(raw: bytes, key: str) -> bytes:
    if not raw.startswith(MAGIC):
        return raw
    try:
        nonce_b64, sealed_b64 = raw[len(MAGIC) :].split(b".", 1)
        nonce = base64.b64decode(nonce_b64, validate=True)
        sealed = base64.b64decode(sealed_b64, validate=True)
        return AESGCM(_key(key)).decrypt(nonce, sealed, MAGIC)
    except AppError:
        raise
    except Exception as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "备份解密失败：口令不对或文件被篡改",
            status_code=500,
        ) from exc
