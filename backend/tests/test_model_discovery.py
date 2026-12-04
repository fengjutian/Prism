import httpx
import pytest

from app.api.v1.integrations import model as model_routes
from app.core.config import settings
from app.services.model_providers.model_discovery import discover_models

PATH = "/api/v1/models/discovery"


@pytest.fixture
def upstream(monkeypatch):
    monkeypatch.setattr(settings, "model_provider", "openai_compatible")
    monkeypatch.setattr(settings, "model_base_url", "https://provider.test/v1/")
    monkeypatch.setattr(settings, "model_api_key", "private-key")

    def install(handler):
        async def discover():
            return await discover_models(httpx.MockTransport(handler))

        monkeypatch.setattr(model_routes, "discover_models", discover)

    return install


@pytest.mark.parametrize("ids", [["b", "a", "b"], []])
def test_catalog(client, upstream, ids):
    def handler(request):
        assert request.method == "GET"
        assert str(request.url) == "https://provider.test/v1/models"
        assert request.headers["authorization"] == "Bearer private-key"
        return httpx.Response(200, json={"data": [{"id": name} for name in ids]})

    upstream(handler)
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.json() == {"models": sorted(set(ids))}


def test_catalog_requires_admin(client, make_key, upstream):
    upstream(lambda _: pytest.fail("Forbidden callers must not reach the provider"))
    viewer = make_key("viewer")
    assert client.get(PATH, headers={"Authorization": f"Bearer {viewer}"}).status_code == 403


@pytest.mark.parametrize(
    ("upstream_status", "expected", "hint"),
    [(401, 502, "HTTP 401"), (404, 502, "GET /models"), (200, 502, "兼容的模型目录"), (None, 504, "超时")],
)
def test_catalog_errors_are_sanitized(client, upstream, upstream_status, expected, hint):
    def handler(request):
        if upstream_status is None:
            raise httpx.ReadTimeout("private-key", request=request)
        return httpx.Response(upstream_status, json={"error": "private-key"})

    upstream(handler)
    response = client.get(PATH)
    assert response.status_code == expected
    assert hint in response.json()["error"]["message"]
    assert "private-key" not in response.text
