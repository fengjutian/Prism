"""签名与 AES：固定口径，不联网。"""

from __future__ import annotations

import base64
import hashlib

import pytest

from prism_gateway import signing

AES_KEY = base64.b64encode(b"k" * 32).decode()[:43]


def test_signature_is_sha1_of_sorted_parts():
    # 官方口径：四段字符串按字典序拼接后 sha1（不是按传入顺序）。
    assert signing.signature("tok", "1700000000", "n") == hashlib.sha1(b"1700000000ntok").hexdigest()
    assert signing.signature("tok", "1700000000", "n", "enc") == hashlib.sha1(
        b"1700000000encntok"
    ).hexdigest()


def test_verify_signature_rejects_missing_fields():
    assert signing.verify_signature("", "1", "n", "", "x") is False
    assert signing.verify_signature("tok", "", "n", "", "x") is False
    assert signing.verify_signature("tok", "1", "n", "", "") is False


def test_verify_signature_accepts_matching_value():
    encrypted = "abc"
    received = signing.signature("tok", "1", "n", encrypted)
    assert signing.verify_signature("tok", "1", "n", encrypted, received) is True


def test_aes_roundtrip_binds_receive_id():
    sealed = signing.encrypt("你好，世界", AES_KEY, "ww-corp")
    assert signing.decrypt(sealed, AES_KEY, "ww-corp") == "你好，世界"


def test_aes_decrypt_rejects_wrong_receive_id():
    sealed = signing.encrypt("x", AES_KEY, "ww-corp")
    with pytest.raises(signing.CryptoError, match="receive_id"):
        signing.decrypt(sealed, AES_KEY, "another-corp")


def test_aes_decrypt_rejects_bad_key():
    with pytest.raises(signing.CryptoError, match="base64"):
        signing.decrypt("AAAA", "not-base64!!", "corp")


def test_aes_decrypt_rejects_tampered_ciphertext():
    sealed = signing.encrypt("x", AES_KEY, "ww-corp")
    broken = base64.b64encode(b"\x00" * 32).decode()
    with pytest.raises(signing.CryptoError):
        signing.decrypt(broken, AES_KEY, "ww-corp")
    assert sealed != broken
