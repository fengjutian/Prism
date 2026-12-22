import pytest

from app.core.config import Settings, settings
from app.core.errors import AppError, ErrorCode
from app.services.model_providers.model_connection import openai_connection
from app.services.model_providers.model_gateway import OpenAICompatibleProvider, get_model_provider
from app.services.model_providers.registry import _legacy_spec


def test_default_requires_real_model(monkeypatch):
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    default = Settings(_env_file=None).model_provider
    assert default == "openai_compatible"
    monkeypatch.setattr(settings, "model_provider", default)
    monkeypatch.setattr(settings, "model_api_key", "")
    assert _legacy_spec().kind == default
    assert isinstance(get_model_provider(), OpenAICompatibleProvider)
    with pytest.raises(AppError, match="MODEL_API_KEY") as exc:
        openai_connection()
    assert exc.value.code == ErrorCode.MODEL_NOT_CONFIGURED


@pytest.mark.parametrize("factory", [_legacy_spec, get_model_provider])
def test_unknown_provider_never_returns_mock(monkeypatch, factory):
    monkeypatch.setattr(settings, "model_provider", "typo")
    with pytest.raises(AppError, match="MODEL_PROVIDER"):
        factory()
