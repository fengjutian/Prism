"""密钥托管抽象：本地 KEK 或外部 KMS/HSM。

P2 的信封加密只依赖这个协议：

- **DEK**（data encryption key）每次写入随机生成，用来加密正文；
- **KEK**（key-encryption key）只负责包住 DEK，永不离开 KMS/HSM；
- 密文里带 `版本号`，所以轮换时旧版本仍可解密（双版本并存）。

`LocalKeyProvider` 用环境变量里的多版本 KEK 做本地实现，接口与真实 KMS
一致；接云 KMS/HSM 时只需要再实现一个 `KeyProvider`，`secrets.py` 不用改。
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

ENVELOPE_PREFIX = "env:"


class KeyProvider(Protocol):
    """KMS/HSM 的最小接口：只包/解 DEK，不碰业务正文。"""

    @property
    def active_version(self) -> int: ...

    def wrap(self, dek: bytes, *, version: int, aad: bytes) -> str: ...

    def unwrap(self, wrapped: str, *, version: int, aad: bytes) -> bytes: ...


def _decode_key(raw: str, label: str) -> bytes:
    try:
        key = base64.b64decode((raw or "").strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"{label} 不是合法 base64：{exc}",
            status_code=503,
        ) from exc
    if len(key) != 32:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            f"{label} 解码后必须是 32 字节（当前 {len(key)} 字节）",
            status_code=503,
        )
    return key


class LocalKeyProvider:
    """本地 KEK 环：`{"版本": "base64 32 字节"}`，active 必须存在。"""

    def __init__(self, keys: dict[int, bytes], active_version: int) -> None:
        if not keys:
            raise AppError(ErrorCode.INTERNAL_ERROR, "KMS 密钥环为空", status_code=503)
        if active_version not in keys:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"KMS 活跃版本 {active_version} 不在密钥环里",
                status_code=503,
            )
        self._keys = keys
        self._active = active_version

    @property
    def active_version(self) -> int:
        return self._active

    def _kek(self, version: int) -> bytes:
        key = self._keys.get(version)
        if key is None:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                f"KMS 密钥版本 {version} 不存在（可能已被轮换掉）",
                status_code=500,
            )
        return key

    def wrap(self, dek: bytes, *, version: int, aad: bytes) -> str:
        nonce = os.urandom(12)
        sealed = AESGCM(self._kek(version)).encrypt(nonce, dek, b"kms:v" + str(version).encode() + aad)
        return f"{base64.b64encode(nonce).decode()}.{base64.b64encode(sealed).decode()}"

    def unwrap(self, wrapped: str, *, version: int, aad: bytes) -> bytes:
        try:
            nonce_b64, sealed_b64 = wrapped.split(".", 1)
            nonce = base64.b64decode(nonce_b64, validate=True)
            sealed = base64.b64decode(sealed_b64, validate=True)
            return AESGCM(self._kek(version)).decrypt(nonce, sealed, b"kms:v" + str(version).encode() + aad)
        except AppError:
            raise
        except Exception as exc:
            raise AppError(
                ErrorCode.INTERNAL_ERROR,
                "无法解开数据密钥：KMS 密钥不匹配或密文被移动过",
                status_code=500,
            ) from exc


def provider_from_settings() -> KeyProvider:
    """从 `SECRETS_KMS_KEYS` 构造本地 KEK 环；云 KMS 在这里换成别的实现。"""
    raw = (settings.secrets_kms_keys or "").strip()
    if not raw:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "未配置 SECRETS_KMS_KEYS：KMS 信封加密要求至少一个 KEK",
            status_code=503,
        )
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR,
            "SECRETS_KMS_KEYS 不是合法 JSON",
            status_code=503,
        ) from exc
    if not isinstance(parsed, dict):
        raise AppError(ErrorCode.INTERNAL_ERROR, "SECRETS_KMS_KEYS 必须是对象", status_code=503)
    keys: dict[int, bytes] = {}
    for version, value in parsed.items():
        try:
            number = int(version)
        except (TypeError, ValueError) as exc:
            raise AppError(ErrorCode.INTERNAL_ERROR, "KMS 版本号必须是整数", status_code=503) from exc
        keys[number] = _decode_key(str(value), f"KMS 版本 {number}")
    return LocalKeyProvider(keys, int(settings.secrets_kms_active_version))
