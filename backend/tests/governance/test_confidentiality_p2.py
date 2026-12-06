"""P2：KMS 信封加密、备份加密、水印令牌与分级建议。"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.backup import crypto as backup_crypto
from app.services.backup.store import read_backup, write_backup
from app.services.governance import sensitivity, watermark
from app.services.governance.secrets import decrypt_for_aad, decrypt_value, encrypt_for_aad, encrypt_value
from app.services.model_providers.model_gateway import ModelReply, StreamDone, TextDelta
from app.services.storage.local import LocalStorageBackend

KEY1 = base64.b64encode(b"a" * 32).decode()
KEY2 = base64.b64encode(b"b" * 32).decode()


def _kms(monkeypatch, *, active: int = 1, keys: dict[str, str] | None = None) -> None:
    monkeypatch.setattr(settings, "secrets_kms_enabled", True, raising=False)
    monkeypatch.setattr(settings, "secrets_kms_keys", json.dumps(keys or {"1": KEY1}), raising=False)
    monkeypatch.setattr(settings, "secrets_kms_active_version", active, raising=False)
    monkeypatch.setattr(settings, "secrets_key", "", raising=False)


def test_kms_envelope_round_trip_and_version_rotation(monkeypatch):
    _kms(monkeypatch)
    cipher = encrypt_value("TOKEN", "plain-value")
    assert cipher.startswith("env:1:")
    assert decrypt_value("TOKEN", cipher) == "plain-value"

    # 轮换到版本 2：旧密文仍可解，新密文带新版本。
    _kms(monkeypatch, active=2, keys={"1": KEY1, "2": KEY2})
    assert decrypt_value("TOKEN", cipher) == "plain-value"
    rotated = encrypt_value("TOKEN", "plain-value")
    assert rotated.startswith("env:2:")
    assert decrypt_value("TOKEN", rotated) == "plain-value"


def test_kms_keeps_aad_binding(monkeypatch):
    _kms(monkeypatch)
    cipher = encrypt_for_aad("x", b"scope:a")
    assert decrypt_for_aad(cipher, b"scope:a") == "x"
    with pytest.raises(AppError):
        decrypt_for_aad(cipher, b"scope:b")


def test_kms_rejects_unknown_key_version(monkeypatch):
    _kms(monkeypatch)
    cipher = encrypt_value("TOKEN", "v")
    _kms(monkeypatch, active=2, keys={"2": KEY2})
    with pytest.raises(AppError):
        decrypt_value("TOKEN", cipher)


def test_legacy_secret_cipher_still_decrypts(monkeypatch):
    monkeypatch.setattr(settings, "secrets_kms_enabled", False, raising=False)
    monkeypatch.setattr(settings, "secrets_key", KEY1, raising=False)
    cipher = encrypt_value("OLD", "legacy")
    assert not cipher.startswith("env:")
    assert decrypt_value("OLD", cipher) == "legacy"


def test_backup_encryption_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "backup_encryption_key", KEY1, raising=False)
    backend = LocalStorageBackend(tmp_path)
    payload = {"format": "prism-backup", "tenant_id": "default", "items": [1, 2, 3]}
    key, size = write_backup(backend, "default", payload, datetime.now(UTC))
    raw = (tmp_path / key).read_bytes()
    assert raw.startswith(backup_crypto.MAGIC)
    assert size == len(raw)
    assert read_backup(backend, key) == payload


def test_backup_encryption_wrong_key_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "backup_encryption_key", KEY1, raising=False)
    backend = LocalStorageBackend(tmp_path)
    key, _ = write_backup(backend, "default", {"format": "x"}, datetime.now(UTC))
    monkeypatch.setattr(settings, "backup_encryption_key", KEY2, raising=False)
    with pytest.raises(AppError):
        read_backup(backend, key)


def test_watermark_token_can_be_verified_and_detects_tamper(monkeypatch):
    monkeypatch.setattr(settings, "secrets_key", KEY1, raising=False)
    token = watermark.build_token(
        tenant_id="default",
        actor="key:abc",
        resource="artifact:a1",
        level="L3",
        issued_at=datetime(2026, 12, 6, 8, 0, tzinfo=UTC),
    )
    payload = watermark.verify_token(token)
    assert payload is not None
    assert payload["level"] == "L3"
    assert payload["resource"] == "artifact:a1"
    assert watermark.verify_token(token[:-1] + ("0" if token[-1] != "0" else "1")) is None


def test_sensitivity_suggestion_picks_highest_rule():
    assert sensitivity.suggest("Q4 预算.xlsx", "").level == "L3"
    assert sensitivity.suggest("notes.md", "这是绝密并购材料").level == "L4"
    plain = sensitivity.suggest("readme.md", "hello", default="L2")
    assert plain.level == "L2"
    assert plain.matched is False


def test_suggestion_endpoint_is_hidden_but_callable(client):
    response = client.post(
        "/api/v1/confidentiality/suggest",
        json={"name": "合同.docx", "text": "客户名单"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["level"] == "L3"
    assert response.json()["matched"] is True


def test_llm_classifier_uses_model_and_falls_back(monkeypatch, client):
    from app.services.governance import classifier

    class FakeGateway:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            pass

        async def stream(self, *, model, messages, tools=None):  # noqa: ARG002
            yield TextDelta('{"level":"L4","reason":"模型判断"}')
            yield StreamDone(ModelReply(text='{"level":"L4","reason":"模型判断"}'))

    monkeypatch.setattr(settings, "sensitivity_classifier", "llm", raising=False)
    monkeypatch.setattr(classifier, "Gateway", FakeGateway)
    response = client.post(
        "/api/v1/confidentiality/suggest",
        json={"name": "notes.md", "text": "普通会议记录"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["level"] == "L4"
    assert response.json()["reasons"] == ["模型判断"]

    class BrokenGateway(FakeGateway):
        async def stream(self, *, model, messages, tools=None):  # noqa: ARG002
            raise RuntimeError("model down")
            yield  # pragma: no cover

    monkeypatch.setattr(classifier, "Gateway", BrokenGateway)
    fallback = client.post(
        "/api/v1/confidentiality/suggest",
        json={"name": "合同.docx", "text": ""},
    )
    assert fallback.status_code == 200
    assert fallback.json()["level"] == "L3"
    assert any("回退规则" in reason for reason in fallback.json()["reasons"])
