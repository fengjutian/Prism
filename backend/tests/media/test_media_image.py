"""Generated image provider: base64 response, tool gating, key redaction."""

from __future__ import annotations

import base64

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.media.image import configured, generate_image
from app.services.tooling.builtin.media import MEDIA_IMAGE_TOOL, ensure_media_tools

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"


def _configure(monkeypatch) -> None:
    monkeypatch.setattr(settings, "media_image_base_url", "https://images.example/v1")
    monkeypatch.setattr(settings, "media_image_api_key", "sk-secret-value")
    monkeypatch.setattr(settings, "media_image_model", "test-image-model")


def test_unconfigured_image_provider_reports_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "media_image_base_url", "")
    monkeypatch.setattr(settings, "media_image_api_key", "")
    assert configured() is False
    with pytest.raises(AppError):
        generate_image("a cat")


def test_generate_image_accepts_base64_png(monkeypatch):
    _configure(monkeypatch)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}]})

    image, suffix = generate_image(
        "a cat", size="1024x1024", transport=httpx.MockTransport(handler)
    )

    assert image == PNG
    assert suffix == ".png"
    assert seen[0].url == "https://images.example/v1/images/generations"
    assert seen[0].headers["Authorization"] == "Bearer sk-secret-value"


def test_generate_image_error_does_not_echo_api_key(monkeypatch):
    _configure(monkeypatch)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "upstream failed"}})

    with pytest.raises(AppError) as excinfo:
        generate_image("a cat", transport=httpx.MockTransport(handler))
    assert "sk-secret-value" not in str(excinfo.value.message)
    assert "sk-secret-value" not in str(excinfo.value.details)


def test_media_tool_is_registered_only_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "media_image_base_url", "")
    monkeypatch.setattr(settings, "media_image_api_key", "")
    with SessionLocal() as db:
        assert ensure_media_tools(db) == []

    _configure(monkeypatch)
    with SessionLocal() as db:
        assert ensure_media_tools(db) == [MEDIA_IMAGE_TOOL]
        assert db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == MEDIA_IMAGE_TOOL)) is not None
        db.rollback()
