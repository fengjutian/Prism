"""飞书事件订阅的签名与 AES 解密。

官方口径：

- 签名：`sha256(timestamp + nonce + encrypt_key + body)` 的十六进制；
- 加密：AES-256-CBC，key = `sha256(encrypt_key)` 的 32 字节摘要，
  IV = 密文前 16 字节；明文 PKCS#7（块大小 16）。

只做纯函数，固定向量可单测；不读环境变量。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_BLOCK = 16


class FeishuCryptoError(ValueError):
    """签名或密文不合法；调用方统一转成 4xx。"""


def signature(encrypt_key: str, timestamp: str, nonce: str, body: bytes) -> str:
    return hashlib.sha256(
        timestamp.encode("utf-8") + nonce.encode("utf-8") + encrypt_key.encode("utf-8") + body
    ).hexdigest()


def verify_signature(
    encrypt_key: str,
    timestamp: str,
    nonce: str,
    body: bytes,
    received: str,
) -> bool:
    if not (encrypt_key and timestamp and nonce and received):
        return False
    return hmac.compare_digest(signature(encrypt_key, timestamp, nonce, body), received)


def _key(encrypt_key: str) -> bytes:
    return hashlib.sha256(encrypt_key.encode("utf-8")).digest()


def decrypt(encrypted: str, encrypt_key: str) -> str:
    if not encrypt_key:
        raise FeishuCryptoError("未配置 Encrypt Key")
    try:
        raw = base64.b64decode(encrypted, validate=True)
    except Exception as exc:  # noqa: BLE001 - 协议错误统一处理
        raise FeishuCryptoError("密文不是合法 base64") from exc
    if len(raw) < _BLOCK * 2 or len(raw) % _BLOCK != 0:
        raise FeishuCryptoError("密文长度非法")
    iv, sealed = raw[:_BLOCK], raw[_BLOCK:]
    decryptor = Cipher(algorithms.AES(_key(encrypt_key)), modes.CBC(iv)).decryptor()
    plain = decryptor.update(sealed) + decryptor.finalize()
    pad = plain[-1]
    if pad < 1 or pad > _BLOCK or plain[-pad:] != bytes([pad]) * pad:
        raise FeishuCryptoError("PKCS#7 填充非法")
    try:
        return plain[:-pad].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FeishuCryptoError("明文不是 UTF-8") from exc


def encrypt(payload: str, encrypt_key: str) -> str:
    """测试与本地联调用；生产只解密。"""
    data = payload.encode("utf-8")
    pad = _BLOCK - len(data) % _BLOCK
    data += bytes([pad]) * pad
    iv = os.urandom(_BLOCK)
    encryptor = Cipher(algorithms.AES(_key(encrypt_key)), modes.CBC(iv)).encryptor()
    sealed = encryptor.update(data) + encryptor.finalize()
    return base64.b64encode(iv + sealed).decode()


def decode_event(body: bytes, encrypt_key: str) -> dict[str, Any]:
    """把回调体解成 JSON 对象；加密体先解 `encrypt` 字段。"""
    try:
        outer = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise FeishuCryptoError("回调不是合法 JSON") from exc
    if not isinstance(outer, dict):
        raise FeishuCryptoError("回调不是 JSON 对象")
    encrypted = outer.get("encrypt")
    if not encrypted:
        return outer
    if not isinstance(encrypted, str):
        raise FeishuCryptoError("encrypt 字段不是字符串")
    try:
        return json.loads(decrypt(encrypted, encrypt_key))
    except ValueError as exc:
        if isinstance(exc, FeishuCryptoError):
            raise
        raise FeishuCryptoError("解密后的内容不是 JSON") from exc
