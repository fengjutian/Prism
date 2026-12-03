"""企业微信 / 微信公众号 / 钉钉共用的签名与 AES 加解密。

微信两家的协议几乎一样，只有 `receive_id` 不同：

- 企业微信：`corp_id`；
- 微信公众号：`app_id`。

算法（官方文档的口径）：

- 签名：`sha1(sort(token, timestamp, nonce, encrypt))`，四段字符串字典序拼接；
- 加密：AES-256-CBC，key = base64decode(EncodingAESKey + "=")，IV = key 前 16 字节；
- 明文结构：`random(16) + msg_len(4, 大端) + msg + receive_id`；
- 填充：PKCS#7，块大小 32。

这里只用标准库 + `cryptography`，不引入微信 SDK。全部是纯函数：
没有全局状态、不读环境变量，所以可以单独做固定向量测试。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

BLOCK_SIZE = 32
_KEY_BYTES = 32


class CryptoError(ValueError):
    """签名 / 解密失败。调用方统一转成 4xx，不把细节回显给平台。"""


# 历史名字：本仓原先叫 WeWorkCryptoError（代码放在 wework.py 里）。
WeWorkCryptoError = CryptoError


def _load_key(encoding_aes_key: str) -> bytes:
    try:
        key = base64.b64decode((encoding_aes_key or "") + "=", validate=True)
    except Exception as exc:  # noqa: BLE001 - 统一成协议错误
        raise CryptoError("EncodingAESKey 不是合法 base64") from exc
    if len(key) != _KEY_BYTES:
        raise CryptoError("EncodingAESKey 解码后必须是 32 字节")
    return key


def signature(token: str, timestamp: str, nonce: str, encrypted: str = "") -> str:
    """字典序排序后 sha1；公众号明文模式没有 `encrypted` 段。"""
    parts = [token, timestamp, nonce]
    if encrypted:
        parts.append(encrypted)
    return hashlib.sha1("".join(sorted(parts)).encode("utf-8")).hexdigest()


def verify_signature(token: str, timestamp: str, nonce: str, encrypted: str, received: str) -> bool:
    if not (token and timestamp and nonce and received):
        return False
    expected = signature(token, timestamp, nonce, encrypted)
    return hmac.compare_digest(expected, received)


def decrypt(encrypted: str, encoding_aes_key: str, receive_id: str) -> str:
    key = _load_key(encoding_aes_key)
    try:
        raw = base64.b64decode(encrypted, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise CryptoError("密文不是合法 base64") from exc
    if not raw or len(raw) % 16 != 0:
        raise CryptoError("密文长度非法")

    decryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
    plain = decryptor.update(raw) + decryptor.finalize()
    pad = plain[-1]
    if pad < 1 or pad > BLOCK_SIZE or plain[-pad:] != bytes([pad]) * pad:
        raise CryptoError("PKCS#7 填充非法")
    plain = plain[:-pad]
    if len(plain) < 20:
        raise CryptoError("明文长度非法")

    msg_len = struct.unpack("!I", plain[16:20])[0]
    if msg_len < 0 or 20 + msg_len > len(plain):
        raise CryptoError("消息长度非法")
    try:
        actual_receive_id = plain[20 + msg_len :].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CryptoError("receive_id 不是 UTF-8") from exc
    if receive_id and actual_receive_id != receive_id:
        raise CryptoError("receive_id 不匹配")
    try:
        return plain[20 : 20 + msg_len].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CryptoError("消息不是 UTF-8") from exc


def encrypt(message: str, encoding_aes_key: str, receive_id: str) -> str:
    key = _load_key(encoding_aes_key)
    msg = message.encode("utf-8")
    data = os.urandom(16) + struct.pack("!I", len(msg)) + msg + receive_id.encode("utf-8")
    pad = BLOCK_SIZE - len(data) % BLOCK_SIZE
    data += bytes([pad]) * pad

    encryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).encryptor()
    sealed = encryptor.update(data) + encryptor.finalize()
    return base64.b64encode(sealed).decode()
