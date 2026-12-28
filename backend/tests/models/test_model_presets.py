"""提供商预设 + 目录库能力存储。

覆盖：预设清单完整性、只读端点、能力存取、目录库优先于环境变量、
容错/严格两种解析、未知 kind 必须失败。
"""

import json
import sqlite3

import pytest
from pydantic import ValidationError

from app.core.config import ProviderConfig, settings
from app.core.errors import AppError
from app.core.model_capabilities import (
    CAPABILITIES_SCHEMA_VERSION,
    ModelCapabilities,
    parse_capabilities,
)
from app.services.model_providers.anthropic_provider import AnthropicProvider
from app.services.model_providers.gateway import build_provider
from app.services.model_providers.local_catalog import (
    CapabilityBlock,
    ProviderInput,
    catalog_capabilities,
    public_record,
    records,
    save_provider,
)
from app.services.model_providers.model_gateway import MockProvider
from app.services.model_providers.presets import (
    AUTH_STYLES,
    PROTOCOLS,
    PROVIDER_KINDS,
    load_provider_presets,
    preset_by_id,
)
from app.services.model_providers.registry import (
    ProviderSpec,
    build_registry,
    get_registry,
    reset_registry,
)

PRESETS_PATH = "/api/v1/models/presets"

# ---------------------------------------------------------------------------
# 预设清单
# ---------------------------------------------------------------------------


def test_preset_catalog_is_complete():
    presets = load_provider_presets()
    assert presets, "预设清单不能为空"
    ids = [preset.id for preset in presets]
    assert len(ids) == len(set(ids)), "预设 id 必须唯一"
    for preset in presets:
        assert preset.name
        assert preset.base_url.startswith("https://") or "127.0.0.1" in preset.base_url
        assert preset.models
        assert preset.kind in PROVIDER_KINDS
        assert preset.protocol in PROTOCOLS
        assert preset.auth_style in AUTH_STYLES


def test_preset_catalog_keeps_frontend_values():
    """前端原来的硬编码搬过来后不能改地址与模型 id。

    改了会让已有用户的「一键填表」指向别的地方。
    """
    expected = {
        "deepseek": ("https://api.deepseek.com", ("deepseek-v4-pro", "deepseek-flash")),
        "minimax": ("https://api.minimax.io/v1", ("MiniMax-M3.1-Flash",)),
        "kimi": ("https://api.moonshot.cn/v1", ("kimi-k2.5",)),
        "qwen": (
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            ("qwen-plus",),
        ),
    }
    for preset_id, (base_url, models) in expected.items():
        preset = preset_by_id(preset_id)
        assert preset is not None
        assert preset.base_url == base_url
        assert preset.models == models
        assert preset.kind == "openai_compatible"
        assert preset.auth_style == "bearer"


def test_minimax_preset_exposes_reasoning_effort():
    preset = preset_by_id("minimax")
    assert preset is not None
    assert preset.capabilities.adapter == "openai_reasoning_effort"
    assert preset.capabilities.effort == "medium"
    assert preset.reasoning.adapter == "openai_reasoning_effort"
    assert "disabled" not in preset.reasoning.modes
    assert "low" in preset.reasoning.efforts


def test_preset_capability_default_applies_when_catalog_empty(tmp_path, monkeypatch):
    _catalog(tmp_path, monkeypatch)
    capability = get_registry().capabilities_for("MiniMax-M3.1-Flash", "local:minimax")
    assert capability is not None
    assert capability.adapter == "openai_reasoning_effort"
    assert capability.effort == "medium"


def test_anthropic_preset_declares_its_own_auth():
    preset = preset_by_id("anthropic")
    assert preset is not None
    assert preset.kind == "anthropic"
    assert preset.protocol == "anthropic_messages"
    assert preset.auth_style == "x-api-key"
    # 扩展思考默认关闭（opt-in）：budget_tokens 必须小于 max_tokens。
    assert preset.capabilities.adapter == "anthropic_budget"
    assert preset.capabilities.mode == "disabled"


def test_unknown_preset_id_is_none():
    assert preset_by_id("no-such-preset") is None


def test_presets_endpoint_lists_presets(client):
    response = client.get(PRESETS_PATH)
    assert response.status_code == 200
    payload = response.json()
    ids = [item["id"] for item in payload]
    assert "anthropic" in ids
    assert "deepseek" in ids
    anthropic = next(item for item in payload if item["id"] == "anthropic")
    assert anthropic["kind"] == "anthropic"
    assert anthropic["auth_style"] == "x-api-key"
    assert anthropic["capabilities"]["vision"] is True
    assert anthropic["reasoning"]["adapter"] == "anthropic_budget"
    # 预设里不含任何凭据字段。
    assert all("api_key" not in item for item in payload)


def test_presets_endpoint_requires_a_credential(client):
    saved = client.headers.pop("Authorization", None)
    try:
        assert client.get(PRESETS_PATH).status_code == 401
    finally:
        if saved is not None:
            client.headers["Authorization"] = saved


# ---------------------------------------------------------------------------
# 目录库里的能力
# ---------------------------------------------------------------------------


def _catalog(tmp_path, monkeypatch) -> str:
    path = tmp_path / "catalog.sqlite3"
    monkeypatch.setattr(settings, "local_model_catalog_path", str(path))
    reset_registry()
    return str(path)


def test_capabilities_round_trip(tmp_path, monkeypatch):
    _catalog(tmp_path, monkeypatch)
    saved = save_provider(
        "sample",
        ProviderInput(
            name="Example",
            base_url="https://example.com/v1",
            api_key="example-test-token",
            enabled=False,
            models=["sample-model"],
            capabilities=CapabilityBlock(
                default=ModelCapabilities(vision=False),
                models={
                    "sample-model": ModelCapabilities(
                        vision=True, adapter="openai_reasoning_effort", mode="enabled", effort="low"
                    )
                },
            ),
        ),
    )
    assert saved.capabilities["models"]["sample-model"]["vision"] is True
    assert saved.capabilities["models"]["sample-model"]["adapter"] == "openai_reasoning_effort"
    # 能力块里不能带出密钥。
    assert "example-test-token" not in saved.model_dump_json()

    capability = catalog_capabilities("sample", "sample-model")
    assert capability is not None
    assert capability.vision is True
    assert capability.effort == "low"


def test_capabilities_fall_back_to_provider_default(tmp_path, monkeypatch):
    _catalog(tmp_path, monkeypatch)
    save_provider(
        "sample",
        ProviderInput(
            name="Example",
            base_url="https://example.com/v1",
            models=["a", "b"],
            capabilities=CapabilityBlock(default=ModelCapabilities(vision=True)),
        ),
    )
    assert catalog_capabilities("sample", "a").vision is True
    assert catalog_capabilities("sample", "b").vision is True


def test_updating_provider_keeps_capabilities_unless_sent(tmp_path, monkeypatch):
    """不传 capabilities = 不动能力。

    前端还没做能力界面，改一次供应商就把能力清空的话，用户连重新填的
    地方都没有。要清空就显式传一个空能力块。
    """
    _catalog(tmp_path, monkeypatch)
    save_provider(
        "sample",
        ProviderInput(
            name="Example",
            base_url="https://example.com/v1",
            models=["sample-model"],
            capabilities=CapabilityBlock(models={"sample-model": ModelCapabilities(vision=True)}),
        ),
    )
    saved = save_provider(
        "sample",
        ProviderInput(name="Renamed", base_url="https://example.com/v1", models=["sample-model"]),
    )
    assert saved.capabilities["models"]["sample-model"]["vision"] is True
    assert catalog_capabilities("sample", "sample-model").vision is True

    cleared = save_provider(
        "sample",
        ProviderInput(
            name="Renamed",
            base_url="https://example.com/v1",
            models=["sample-model"],
            capabilities=CapabilityBlock(),
        ),
    )
    assert cleared.capabilities.get("models", {}) == {}
    assert catalog_capabilities("sample", "sample-model") is None


def test_missing_capabilities_return_none(tmp_path, monkeypatch):
    _catalog(tmp_path, monkeypatch)
    save_provider(
        "sample",
        ProviderInput(name="Example", base_url="https://example.com/v1", models=["a"]),
    )
    assert catalog_capabilities("sample", "a") is None
    assert catalog_capabilities("nobody", "a") is None


def test_old_database_without_capabilities_column(tmp_path, monkeypatch):
    """老库没有 capabilities 列：读取不能炸，写入时补列。"""
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE providers (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
        "base_url TEXT NOT NULL, enabled INTEGER NOT NULL, models TEXT NOT NULL, secret TEXT NOT NULL)"
    )
    db.execute("INSERT INTO providers VALUES ('old', 'Old', 'https://example.com/v1', 0, '[\"m\"]', '')")
    db.commit()
    db.close()
    monkeypatch.setattr(settings, "local_model_catalog_path", str(path))
    reset_registry()

    # 老库读得出来（能力为空）。
    row = records()[0]
    assert public_record(row).capabilities == {}

    saved = save_provider("old", ProviderInput(name="Old2", base_url="https://example.com/v1", models=["m"]))
    assert saved.capabilities == {}
    columns = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(providers)")}
    assert "capabilities" in columns


def _write_raw_row(path: str, capabilities: str) -> None:
    """绕过校验直接写一行能力（模拟「别的版本写的」）。"""
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE IF NOT EXISTS providers (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
        "base_url TEXT NOT NULL, enabled INTEGER NOT NULL, models TEXT NOT NULL, "
        "secret TEXT NOT NULL, capabilities TEXT NOT NULL DEFAULT '{}')"
    )
    db.execute(
        "INSERT INTO providers VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("raw", "Raw", "https://example.com/v1", 0, json.dumps(["m"]), "", capabilities),
    )
    db.commit()
    db.close()


def test_unknown_capability_field_is_rejected_or_dropped(tmp_path, monkeypatch):
    """能力模型是 extra="forbid"：两种读取行为都要钉住。"""
    path = tmp_path / "catalog.sqlite3"
    monkeypatch.setattr(settings, "local_model_catalog_path", str(path))
    reset_registry()
    _write_raw_row(
        str(path),
        json.dumps({"version": CAPABILITIES_SCHEMA_VERSION, "models": {"m": {"vision": True, "bogus": 1}}}),
    )

    # 严格读：整条记录读不出来。
    with pytest.raises(ValidationError):
        catalog_capabilities("raw", "m", strict=True)

    # 容错读：未知字段丢掉，已知字段照读。
    capability = catalog_capabilities("raw", "m", strict=False)
    assert capability is not None
    assert capability.vision is True
    assert not hasattr(capability, "bogus")


def test_newer_capability_version_is_not_guessed(tmp_path, monkeypatch):
    path = tmp_path / "catalog.sqlite3"
    monkeypatch.setattr(settings, "local_model_catalog_path", str(path))
    reset_registry()
    _write_raw_row(
        str(path),
        json.dumps({"version": CAPABILITIES_SCHEMA_VERSION + 1, "models": {"m": {"vision": True}}}),
    )

    with pytest.raises(ValueError):
        catalog_capabilities("raw", "m", strict=True)
    # 容错读：读不懂就不猜（返回 None，让调用方回落）。
    assert catalog_capabilities("raw", "m", strict=False) is None


def test_parse_capabilities_strict_and_tolerant():
    payload = {"vision": True, "unknown": 1}
    with pytest.raises(ValidationError):
        parse_capabilities(payload, strict=True)
    parsed = parse_capabilities(payload, strict=False)
    assert parsed is not None and parsed.vision is True
    # 元字段（版本号）在两种模式下都被剥掉。
    assert parse_capabilities({"version": 1, "vision": True}, strict=True).vision is True


# ---------------------------------------------------------------------------
# 优先级：目录库 > 环境变量
# ---------------------------------------------------------------------------


def test_catalog_capabilities_win_over_env(tmp_path, monkeypatch):
    _catalog(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "model_capabilities", {"sample-model": ModelCapabilities(vision=True)})
    save_provider(
        "sample",
        ProviderInput(
            name="Example",
            base_url="https://example.com/v1",
            models=["sample-model"],
            capabilities=CapabilityBlock(
                models={"sample-model": ModelCapabilities(vision=False, adapter="thinking", mode="enabled")}
            ),
        ),
    )
    reset_registry()
    registry = get_registry()

    capability = registry.capabilities_for("sample-model", "local:sample")
    assert capability is not None
    assert capability.adapter == "thinking"

    # 环境变量那条路径**逐字节不变**：没给上游时仍然按 model id 查。
    assert registry.capabilities_for("sample-model") is settings.model_capabilities["sample-model"]


def test_env_path_is_untouched_without_catalog_entry(tmp_path, monkeypatch):
    _catalog(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "model_capabilities", {"sample-model": ModelCapabilities(vision=True)})
    save_provider(
        "sample",
        ProviderInput(name="Example", base_url="https://example.com/v1", models=["sample-model"]),
    )
    reset_registry()
    registry = get_registry()

    # 目录里没配能力 → 回落环境变量，行为与改动前一致。
    assert (
        registry.capabilities_for("sample-model", "local:sample") is (settings.model_capabilities["sample-model"])
    )
    # 按 "上游/模型" 精确配置的旧路径也没变。
    scoped = ModelCapabilities(vision=False)
    monkeypatch.setattr(settings, "model_capabilities", {"local:sample/sample-model": scoped})
    reset_registry()
    assert get_registry().capabilities_for("sample-model", "local:sample") is scoped


# ---------------------------------------------------------------------------
# 未知 kind 必须失败
# ---------------------------------------------------------------------------


def test_unknown_kind_fails_at_build_time():
    with pytest.raises(AppError):
        build_registry({"weird": ProviderConfig(kind="weird")}, [])


def test_unknown_kind_is_not_silently_mock():
    with pytest.raises(AppError):
        build_provider(ProviderSpec(id="x", kind="weird"))


def test_known_kinds_build_their_provider():
    assert isinstance(
        build_provider(ProviderSpec(id="a", kind="anthropic", base_url="https://x.test")), AnthropicProvider
    )
    assert isinstance(build_provider(ProviderSpec(id="m", kind="mock")), MockProvider)


# ---------------------------------------------------------------------------
# 能力适配器
# ---------------------------------------------------------------------------


def test_existing_adapters_are_unchanged():
    effort = ModelCapabilities(adapter="openai_reasoning_effort", mode="enabled", effort="low")
    assert effort.reasoning_fields() == {"reasoning_effort": "low"}
    assert ModelCapabilities(adapter="openai_reasoning_effort", mode="disabled").reasoning_fields() == {
        "reasoning_effort": "none"
    }
    assert ModelCapabilities(adapter="thinking", mode="enabled", effort="low").reasoning_fields() == {
        "thinking": {"type": "enabled"},
        "reasoning_effort": "low",
    }
    assert ModelCapabilities(adapter="openrouter", mode="enabled", effort="low").reasoning_fields() == {
        "reasoning": {"enabled": True, "effort": "low"}
    }


def test_new_adapters_map_to_their_own_fields():
    assert ModelCapabilities(adapter="anthropic_budget", effort="4096").reasoning_fields() == {
        "thinking": {"type": "enabled", "budget_tokens": 4096}
    }
    # 读不出整数预算就不发这个字段（发半截的会被上游拒）。
    assert ModelCapabilities(adapter="anthropic_budget", effort="high").reasoning_fields() == {}
    assert ModelCapabilities(adapter="anthropic_budget", mode="disabled", effort="4096").reasoning_fields() == {}
    assert ModelCapabilities(adapter="dashscope", mode="enabled", effort="1024").reasoning_fields() == {
        "enable_thinking": True,
        "thinking_budget": 1024,
    }
    assert ModelCapabilities(adapter="status_only", mode="enabled").reasoning_fields() == {}
    nested = ModelCapabilities(adapter="thinking_nested_effort", mode="enabled", effort="low")
    assert nested.reasoning_fields() == {"thinking": {"type": "enabled", "effort": "low"}}


def test_new_adapters_are_opt_in():
    """默认配置一个字段都不发（对现有回归零影响）。"""
    assert ModelCapabilities().reasoning_fields() == {}
    assert ModelCapabilities(vision=True).reasoning_fields() == {}
