from app.core.config import settings
from app.services.model_providers.local_catalog import ProviderInput, provider_key, records, save_provider
from app.services.model_providers.registry import get_registry


def test_local_provider_is_persistent_and_routes_only_when_enabled(tmp_path, monkeypatch):
    path = tmp_path / "catalog.sqlite3"
    monkeypatch.setattr(settings, "local_model_catalog_path", str(path))
    payload = ProviderInput(
        name="Example",
        base_url="https://example.com/v1",
        api_key="example-test-token",
        enabled=True,
        models=["sample-model"],
    )
    saved = save_provider("sample", payload)
    assert saved.has_key and "example-test-token" not in saved.model_dump_json()
    assert b"example-test-token" not in path.read_bytes()
    assert provider_key(records()[0]) == "example-test-token"

    alias = "local:sample:sample-model"
    (candidate,) = get_registry().candidates(alias)
    assert candidate.upstream_model == "sample-model"
    assert candidate.spec.base_url == "https://example.com/v1"

    save_provider("sample", payload.model_copy(update={"enabled": False, "api_key": None}))
    assert provider_key(records()[0]) == "example-test-token"
    assert not get_registry().candidates(alias)
