"""新 Agent 的默认模型：页面设置优先，其次环境变量 `MODEL_NAME`。

默认模型存在**本地模型目录**的 SQLite 里（与供应商清单同一份配置），
所以每个用例都把目录指到 tmp 目录，避免污染仓库里的 `.local/`。
"""

from uuid import uuid4

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.services.identity.api_keys import ApiKeyService
from app.services.model_providers.local_catalog import (
    FailoverPolicy,
    configured_default_model,
    configured_failover_policy,
    default_model_source,
    effective_default_model,
    save_default_model,
)
from app.services.model_providers.registry import get_registry, reset_registry


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """指向临时目录，并把环境变量兜底值固定成 `env-model`。"""
    path = tmp_path / "catalog.sqlite3"
    monkeypatch.setattr(settings, "local_model_catalog_path", str(path))
    monkeypatch.setattr(settings, "model_name", "env-model")
    return path


@pytest.fixture
def platform_admin_key(admin_auth):
    """造一把平台超管密钥（`ApiKeyService.create` 不开放这个开关，只能改库）。

    显式依赖 `admin_auth`：它负责设置请求头，必须在它之后才能换成超管密钥。
    """

    def _factory() -> str:
        with SessionLocal() as db:
            record, raw = ApiKeyService(db).create(name=f"platform-{uuid4().hex[:8]}", role="admin")
            record.is_platform_admin = True
            db.commit()
            return raw

    return _factory


# ---------------------------------------------------------------------------
# 存储：目录设置 → 环境变量
# ---------------------------------------------------------------------------


def test_falls_back_to_model_name_without_creating_the_catalog(catalog):
    assert configured_default_model() == ""
    assert effective_default_model() == "env-model"
    assert default_model_source() == "env"
    # 纯读不该建库：什么都没配置过时目录文件仍然不存在。
    assert not catalog.exists()


def test_saved_default_model_wins_and_persists(catalog):
    assert save_default_model(" local:deepseek:deepseek-v4-pro ") == "local:deepseek:deepseek-v4-pro"

    assert configured_default_model() == "local:deepseek:deepseek-v4-pro"
    assert effective_default_model() == "local:deepseek:deepseek-v4-pro"
    assert default_model_source() == "catalog"
    # 值来自磁盘而不是内存：换一个连接重新读也一样。
    assert effective_default_model() == "local:deepseek:deepseek-v4-pro"


def test_clearing_falls_back_to_model_name(catalog):
    save_default_model("dir-model")

    assert save_default_model("") == ""
    assert configured_default_model() == ""
    assert effective_default_model() == "env-model"
    assert default_model_source() == "env"


@pytest.mark.parametrize("bad", ["a b", "a\tb", "x" * 121, "model*"])
def test_invalid_default_model_is_rejected(catalog, bad):
    with pytest.raises(AppError) as error:
        save_default_model(bad)

    assert error.value.status_code == 422
    assert configured_default_model() == ""


# ---------------------------------------------------------------------------
# 接口：读不设限，写要平台超管
# ---------------------------------------------------------------------------


def test_viewer_can_read_the_default_model(client, catalog, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"

    response = client.get("/api/v1/models/default")

    assert response.status_code == 200, response.text
    assert response.json() == {"model": "env-model", "source": "env"}


def test_tenant_admin_cannot_write_the_default_model(client, catalog, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('admin')}"

    response = client.put("/api/v1/models/default", json={"model": "dir-model"})

    assert response.status_code == 403, response.text
    assert configured_default_model() == ""


def test_invalid_model_is_rejected_by_the_api(client, catalog, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    response = client.put("/api/v1/models/default", json={"model": "bad model"})

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


def test_platform_admin_sets_default_model_and_new_agent_uses_it(client, catalog, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"

    saved = client.put("/api/v1/models/default", json={"model": "dir-model"})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"model": "dir-model", "source": "catalog"}

    created = client.post("/api/v1/agents", json={"name": "用默认模型"})
    assert created.status_code == 201, created.text
    assert created.json()["model"] == "dir-model"


def test_explicit_model_still_wins(client, catalog):
    save_default_model("dir-model")

    created = client.post("/api/v1/agents", json={"name": "显式模型", "model": "explicit-model"})

    assert created.status_code == 201, created.text
    assert created.json()["model"] == "explicit-model"


def test_empty_put_clears_the_setting(client, catalog, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    client.put("/api/v1/models/default", json={"model": "dir-model"})

    cleared = client.put("/api/v1/models/default", json={"model": ""})

    assert cleared.status_code == 200, cleared.text
    assert cleared.json() == {"model": "env-model", "source": "env"}


def test_platform_admin_configures_ordered_model_failover(client, catalog, platform_admin_key):
    client.headers["Authorization"] = f"Bearer {platform_admin_key()}"
    for provider_id, model in (("minimax", "MiniMax-M3.1-Flash"), ("deepseek", "deepseek-v4-pro")):
        saved = client.put(
            f"/api/v1/models/providers/{provider_id}",
            json={
                "name": provider_id,
                "base_url": f"https://{provider_id}.example.com/v1",
                "api_key": "test-key",
                "enabled": True,
                "models": [model],
            },
        )
        assert saved.status_code == 200, saved.text

    policy = {
        "rules": [
            {
                "id": "rule-minimax",
                "primary_model": "local:minimax:MiniMax-M3.1-Flash",
                "fallback_models": ["local:deepseek:deepseek-v4-pro"],
            },
            {
                "id": "rule-deepseek",
                "primary_model": "local:deepseek:deepseek-v4-pro",
                "fallback_models": ["local:minimax:MiniMax-M3.1-Flash"],
            },
        ]
    }
    saved = client.put("/api/v1/models/failover", json=policy)
    assert saved.status_code == 200, saved.text
    assert saved.json() == policy
    assert configured_failover_policy() == FailoverPolicy(**policy)

    reset_registry()
    candidates = get_registry().candidates(policy["rules"][0]["primary_model"])
    assert [(item.provider_id, item.upstream_model) for item in candidates] == [
        ("local:minimax", "MiniMax-M3.1-Flash"),
        ("local:deepseek", "deepseek-v4-pro"),
    ]
    reverse = get_registry().candidates(policy["rules"][1]["primary_model"])
    assert [(item.provider_id, item.upstream_model) for item in reverse] == [
        ("local:deepseek", "deepseek-v4-pro"),
        ("local:minimax", "MiniMax-M3.1-Flash"),
    ]


def test_tenant_admin_cannot_change_model_failover(client, catalog, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('admin')}"
    response = client.put(
        "/api/v1/models/failover",
        json={"rules": [{"primary_model": "local:minimax:model", "fallback_models": []}]},
    )
    assert response.status_code == 403, response.text
