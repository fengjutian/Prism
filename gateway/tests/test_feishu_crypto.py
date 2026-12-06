"""飞书签名与 AES 解密的固定口径。"""

from __future__ import annotations

import hashlib
import json

import pytest

from prism_gateway.channels import feishu_crypto


def test_signature_order_is_timestamp_nonce_key_body():
    body = b'{"a":1}'
    expected = hashlib.sha256(b"123" + b"n1" + b"key" + body).hexdigest()
    assert feishu_crypto.signature("key", "123", "n1", body) == expected
    assert feishu_crypto.verify_signature("key", "123", "n1", body, expected)
    assert not feishu_crypto.verify_signature("key", "123", "n1", body, "bad")


def test_encrypt_round_trip_and_decrypt_json():
    payload = json.dumps({"type": "event", "text": "你好"}, ensure_ascii=False)
    sealed = feishu_crypto.encrypt(payload, "encrypt-key")
    assert feishu_crypto.decrypt(sealed, "encrypt-key") == payload
    body = json.dumps({"encrypt": sealed}).encode()
    assert feishu_crypto.decode_event(body, "encrypt-key")["text"] == "你好"


def test_decrypt_rejects_tampered_ciphertext():
    import base64

    sealed = feishu_crypto.encrypt("{}", "encrypt-key")
    raw = bytearray(base64.b64decode(sealed))
    raw[-1] ^= 0xFF
    with pytest.raises(feishu_crypto.FeishuCryptoError):
        feishu_crypto.decrypt(base64.b64encode(bytes(raw)).decode(), "encrypt-key")
