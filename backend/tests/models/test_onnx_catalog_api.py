"""ONNX 模型目录接口。

边界与 Ollama 目录一致：**平台超管专用**（模型落在这台机器上，全租户共享）。
另外守住两条只有接口层才看得见的规则：删正在用的模型给 409、非法名字给 422。
"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.core.tenancy import DEFAULT_TENANT
from app.db.session import SessionLocal
from app.services.identity.api_keys import ApiKeyService
from app.services.knowledge_base import onnx_catalog

H = lambda raw: {"Authorization": f"Bearer {raw}"}  # noqa: E731

_MODEL_BYTES = b"\x08\x07\x12\x04test"
_TOKENIZER = '{"version":"1.0","model":{"type":"BPE"}}'


def _platform_key() -> str:
    with SessionLocal() as db:
        key, raw = ApiKeyService(db).create(name="platform-admin", role="admin", tenant_id=DEFAULT_TENANT)
        key.is_platform_admin = True
        db.commit()
    return raw


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    root = tmp_path / "onnx-models"
    root.mkdir()
    monkeypatch.setattr(settings, "knowledge_onnx_models_dir", str(root))
    monkeypatch.setattr(settings, "knowledge_onnx_model_name", "")
    monkeypatch.setattr(settings, "knowledge_onnx_model_path", "")
    return root


def _model(root, name: str, *, complete: bool = True):
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / onnx_catalog.ONNX_FILENAME).write_bytes(_MODEL_BYTES)
    if complete:
        (directory / onnx_catalog.TOKENIZER_FILENAME).write_text(_TOKENIZER, encoding="utf-8")
    return directory


def test_list_requires_platform_admin(client, make_key, catalog):
    _model(catalog, "bge-small")

    response = client.get("/api/v1/model-downloads/onnx/models", headers=H(make_key("admin")))

    assert response.status_code == 403


def test_list_reports_usable_and_broken_models(client, catalog):
    _model(catalog, "bge-small")
    _model(catalog, "half", complete=False)

    response = client.get("/api/v1/model-downloads/onnx/models", headers=H(_platform_key()))

    assert response.status_code == 200, response.text
    models = {item["name"]: item for item in response.json()}
    assert models["bge-small"]["usable"] is True
    assert models["half"]["usable"] is False
    assert any("tokenizer.json" in problem for problem in models["half"]["problems"])


def test_delete_removes_the_model_directory(client, catalog):
    directory = _model(catalog, "old-model")

    response = client.delete(
        "/api/v1/model-downloads/onnx/models",
        params={"name": "old-model"},
        headers=H(_platform_key()),
    )

    assert response.status_code == 204, response.text
    assert not directory.exists()


def test_delete_of_the_active_model_is_a_conflict(client, catalog, monkeypatch):
    _model(catalog, "bge-small")
    monkeypatch.setattr(settings, "knowledge_onnx_model_name", "bge-small")

    response = client.delete(
        "/api/v1/model-downloads/onnx/models",
        params={"name": "bge-small"},
        headers=H(_platform_key()),
    )

    assert response.status_code == 409
    assert (catalog / "bge-small").exists()


def test_delete_of_unknown_model_is_a_404(client, catalog):
    response = client.delete(
        "/api/v1/model-downloads/onnx/models",
        params={"name": "nope"},
        headers=H(_platform_key()),
    )
    assert response.status_code == 404


def test_delete_with_illegal_name_is_a_422(client, catalog):
    response = client.delete(
        "/api/v1/model-downloads/onnx/models",
        params={"name": "../escape"},
        headers=H(_platform_key()),
    )
    assert response.status_code == 422
