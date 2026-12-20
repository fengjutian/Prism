"""Independent ONNX inference service and API validation."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.services.knowledge_base import onnx_service


class _Provider:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(text)), 0.5] for text in texts]


def test_onnx_service_uses_selected_model(monkeypatch):
    monkeypatch.setattr(
        onnx_service.onnx_catalog,
        "resolve_model",
        lambda name: ("/models/demo/model.onnx", "/models/demo/tokenizer.json"),
    )
    monkeypatch.setattr(
        onnx_service.onnx_embedding,
        "build_onnx_provider",
        lambda **kwargs: _Provider(),
    )
    result = onnx_service.embed_texts(["ab", "cde"], model_name="demo")
    assert result["model"] == "demo"
    assert result["dimension"] == 2
    assert result["vectors"] == [[2.0, 0.5], [3.0, 0.5]]


def test_onnx_service_falls_back_to_first_usable_model(monkeypatch):
    monkeypatch.setattr(onnx_service.onnx_catalog, "active_model_name", lambda: "")
    monkeypatch.setattr(
        onnx_service.onnx_catalog,
        "scan_models",
        lambda: [
            SimpleNamespace(name="broken", usable=False),
            SimpleNamespace(name="ready", usable=True),
        ],
    )
    monkeypatch.setattr(
        onnx_service.onnx_catalog,
        "resolve_model",
        lambda name: (f"/models/{name}/model.onnx", f"/models/{name}/tokenizer.json"),
    )
    monkeypatch.setattr(
        onnx_service.onnx_embedding,
        "build_onnx_provider",
        lambda **kwargs: _Provider(),
    )
    assert onnx_service.embed_texts(["hello"])["model"] == "ready"


def test_onnx_service_without_models_reports_not_configured(monkeypatch):
    monkeypatch.setattr(onnx_service.onnx_catalog, "active_model_name", lambda: "")
    monkeypatch.setattr(onnx_service.onnx_catalog, "scan_models", lambda: [])
    with pytest.raises(AppError) as excinfo:
        onnx_service.embed_texts(["hello"])
    assert excinfo.value.status_code == 424


def test_onnx_status_api_is_available(client, monkeypatch):
    monkeypatch.setattr(
        onnx_service,
        "status",
        lambda: {
            "available": True,
            "active_model": "demo",
            "runtime": "onnxruntime+tokenizers",
            "models": [
                {
                    "name": "demo",
                    "directory": "/models/demo",
                    "size_bytes": 123,
                    "active": True,
                    "usable": True,
                    "problems": [],
                }
            ],
        },
    )
    response = client.get("/api/v1/onnx/status")
    assert response.status_code == 200, response.text
    assert response.json()["available"] is True
    assert response.json()["active_model"] == "demo"


def test_onnx_service_status_lists_models(monkeypatch):
    monkeypatch.setattr(
        onnx_service.onnx_catalog,
        "scan_models",
        lambda: [
            SimpleNamespace(
                name="demo",
                directory="/models/demo",
                size_bytes=123,
                active=True,
                usable=True,
                problems=[],
            )
        ],
    )
    monkeypatch.setattr(onnx_service.onnx_catalog, "active_model_name", lambda: "demo")
    status = onnx_service.status()
    assert status["available"] is True
    assert status["active_model"] == "demo"
    assert status["models"][0]["name"] == "demo"
