"""租户级运行时配置管理。

守住六条边界：

1. **默认关闭**：所有 `Settings` 读取逐字节不变（不查库、不解密）；
2. **改完立即生效**：界面改一个白名单键，读取层立刻拿到新值，不必重启；
3. **加密落库 + 列表不返回明文**：密文里找不到明文，接口响应里也找不到；
4. **环境变量优先于界面值**：运维的最终控制权；
5. **非白名单键被拒**（422）：凭据类键走这条路一律拒；
6. **租户隔离 + 审计留痕**：A 租户改不动 B 租户，改了必有审计。
"""

from __future__ import annotations

import base64
import os
from contextlib import contextmanager

import pytest
from sqlalchemy import select

from app.api.v1.operations.runtime_settings import router as runtime_settings_router
from app.core import runtime_config
from app.core.config import Settings, settings
from app.core.errors import ErrorCode
from app.db.session import SessionLocal
from app.main import app
from app.models.entities import AuditLog, RuntimeSetting
from app.services.governance.secrets import decrypt_for_aad
from app.services.operations.runtime_settings import aad_for, decode_value

KEY = base64.b64encode(b"r" * 32).decode()


@pytest.fixture(scope="session", autouse=True)
def _register_runtime_setting_routes(client):
    """把运行时配置路由挂到 app 上。

    `main.py` 由集成方统一注册路由，这里做个**幂等**兜底：
    已经挂过就跳过，免得同一个路由挂两次。
    """
    if not any(getattr(route, "path", None) == "/api/v1/runtime-settings" for route in app.routes):
        app.include_router(runtime_settings_router)


@pytest.fixture(autouse=True)
def _clean_runtime_cache():
    """缓存是进程级的：每个用例前后都清干净。

    `conftest.py` 的 `clean_tables` 会清空业务表，但缓存不会跟着清——
    不清的话，上一个用例写的值会漏进下一个用例。
    """
    runtime_config.clear_cache()
    yield
    runtime_config.clear_cache()


@pytest.fixture
def runtime_settings_enabled(monkeypatch):
    """打开开关并配好加密密钥。"""
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    monkeypatch.setattr(settings, "secrets_key", KEY)
    runtime_config.clear_cache()


@contextmanager
def env_override(key: str, value):
    """模拟运维**显式**设置环境变量。

    真实部署里这件事发生在进程启动前：`Settings` 从环境变量读到值，
    该键从此归环境变量管。两件事都要做——把变量放进 `os.environ`，
    并把 `settings` 里的值同步过去（`Settings` 是导入时加载一次的快照）。

    收尾时把环境变量、字段值与 `model_fields_set` 都复原。

    快照与复原都走 `settings.raw`（底层那个 `Settings` 实例）：
    这一层模拟的是**运维改全局配置**，而 `settings` 代理在开关打开后
    读的是**当前租户**的生效值——拿它当「原始值」会把租户值写回全局。
    """
    env_name = key.upper()
    original_value = getattr(settings.raw, key)
    original_fields = set(settings.raw.__pydantic_fields_set__)
    had_env = env_name in os.environ
    original_env = os.environ.get(env_name)
    try:
        os.environ[env_name] = str(value)
        setattr(settings.raw, key, value)
        yield
    finally:
        if had_env:
            os.environ[env_name] = original_env  # type: ignore[assignment]
        else:
            os.environ.pop(env_name, None)
        setattr(settings.raw, key, original_value)
        settings.raw.__pydantic_fields_set__.clear()
        settings.raw.__pydantic_fields_set__.update(original_fields)


def _items(body: dict) -> dict:
    return {item["key"]: item for item in body["items"]}


# ---------------------------------------------------------------------------
# 1. 默认关闭：行为逐字节不变
# ---------------------------------------------------------------------------


def test_disabled_by_default_keeps_settings_reads_unchanged(client, monkeypatch):
    """开关默认关：读到的就是 `Settings` 的值，一个字节都不多。"""
    # 产品默认是关的——这是模型字段的默认值，与部署无关。
    assert Settings.model_fields["runtime_settings_enabled"].default is False
    # 行为断言必须显式钉住状态：部署方的 `.env` 开着这个开关时，
    # 「默认关闭」那条路根本走不到，本地与 CI 会得出不同结论。
    monkeypatch.setattr(settings, "runtime_settings_enabled", False)
    assert not settings.runtime_settings_enabled
    for key in runtime_config.WHITELIST:
        # 值与直接读 `Settings` 完全一致（不查库、不解密、不进缓存）
        assert runtime_config.get_setting(key) == getattr(settings, key)
        expected = runtime_config.SOURCE_ENV if runtime_config.env_explicit(key) else runtime_config.SOURCE_DEFAULT
        assert runtime_config.resolve(key).source == expected


def test_disabled_endpoints_do_not_exist(client, monkeypatch):
    """功能没开就当没有这个接口（404），不是 5xx。"""
    monkeypatch.setattr(settings, "runtime_settings_enabled", False)
    assert client.get("/api/v1/runtime-settings").status_code == 404
    assert client.get("/api/v1/runtime-settings/effective").status_code == 404
    response = client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 1})
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 2. 改完立即生效
# ---------------------------------------------------------------------------


def test_enabled_change_takes_effect_immediately(client, runtime_settings_enabled):
    """界面改一个白名单键 → 读取层立刻拿到新值（不必重启）。"""
    response = client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})
    assert response.status_code == 200, response.text

    assert runtime_config.get_setting("context_max_chars") == 12345
    resolved = runtime_config.resolve("context_max_chars")
    assert resolved.source == runtime_config.SOURCE_TENANT

    effective = client.get("/api/v1/runtime-settings/effective").json()
    value = _items(effective)["context_max_chars"]
    assert value["value"] == 12345
    assert value["source"] == runtime_config.SOURCE_TENANT


def test_delete_falls_back_to_the_environment(client, runtime_settings_enabled):
    """删掉租户级覆盖 → 回到环境变量 / 默认值。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})
    assert runtime_config.get_setting("context_max_chars") == 12345

    response = client.delete("/api/v1/runtime-settings/context_max_chars")
    assert response.status_code == 204, response.text
    assert runtime_config.get_setting("context_max_chars") == settings.context_max_chars


# ---------------------------------------------------------------------------
# 3. 加密落库 + 列表接口不返回明文
# ---------------------------------------------------------------------------


def test_value_is_encrypted_at_rest(client, runtime_settings_enabled):
    """落库的是密文：明文既不在库里，也不在接口响应里。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})

    with SessionLocal() as db:
        row = db.scalars(select(RuntimeSetting).where(RuntimeSetting.key == "context_max_chars")).first()
        assert row is not None
        assert row.value != "12345"
        assert "12345" not in row.value
        # 但它确实能解回原值
        plaintext = decrypt_for_aad(row.value, aad_for("default", "context_max_chars"))
        assert decode_value(plaintext, row.value_type) == 12345

    listing = client.get("/api/v1/runtime-settings")
    assert listing.status_code == 200, listing.text
    assert "12345" not in listing.text
    item = _items(listing.json())["context_max_chars"]
    assert item["has_value"] is True
    # 列表里根本没有「值」这个字段
    assert "value" not in item


def test_writing_without_a_secrets_key_is_refused(client, monkeypatch):
    """没配密钥就不许写（503），绝不降级成明文。"""
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    monkeypatch.setattr(settings, "secrets_key", "")
    response = client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})
    assert response.status_code == 503, response.text
    assert "SECRETS_KEY" in response.json()["error"]["message"]
    with SessionLocal() as db:
        assert db.scalars(select(RuntimeSetting)).all() == []


# ---------------------------------------------------------------------------
# 4. 环境变量优先于界面值
# ---------------------------------------------------------------------------


def test_env_var_overrides_the_ui_value(client, runtime_settings_enabled):
    """运维显式设过的环境变量盖过界面上的值。"""
    with env_override("context_max_chars", 99999):
        response = client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})
        assert response.status_code == 200, response.text

        assert runtime_config.get_setting("context_max_chars") == 99999
        assert runtime_config.resolve("context_max_chars").source == runtime_config.SOURCE_ENV

        effective = client.get("/api/v1/runtime-settings/effective").json()
        value = _items(effective)["context_max_chars"]
        assert value["value"] == 99999
        assert value["source"] == runtime_config.SOURCE_ENV

        # 界面上的值仍然记下来了（环境变量删掉之后它就会顶上来），
        # 但 `source` 会如实说明当前生效值来自环境变量。
        item = _items(client.get("/api/v1/runtime-settings").json())["context_max_chars"]
        assert item["has_value"] is True
        assert item["source"] == runtime_config.SOURCE_ENV


def test_ui_value_applies_when_env_is_not_explicit(client, runtime_settings_enabled, monkeypatch):
    """没有显式环境变量时，界面上的值就该生效（默认值的字段不算「显式」）。"""
    monkeypatch.delenv("CONTEXT_MAX_CHARS", raising=False)
    assert not runtime_config.env_explicit("context_max_chars")
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})
    assert runtime_config.get_setting("context_max_chars") == 12345


def test_runtime_assignment_is_not_an_explicit_env_setting(client, runtime_settings_enabled):
    """运行期改一次 `settings` 不等于「运维在环境变量里钉死了这个键」。

    仓库里不少测试用 `monkeypatch.setattr(settings, ...)` 临时改配置；
    赋值会被还原，字段名却会永久留在 `model_fields_set` 里。
    拿它当判据，租户级覆盖就再也生效不了。
    """
    monkeypatch_value = settings.context_max_chars
    try:
        settings.context_max_chars = 4242
        assert not runtime_config.env_explicit("context_max_chars")
        client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})
        assert runtime_config.get_setting("context_max_chars") == 12345
    finally:
        settings.context_max_chars = monkeypatch_value


# ---------------------------------------------------------------------------
# 5. 白名单
# ---------------------------------------------------------------------------


def test_non_whitelisted_key_is_rejected(client, runtime_settings_enabled):
    """凭据类键不走这条路：422，且不落库。"""
    response = client.put("/api/v1/runtime-settings/model_api_key", json={"value": "sk-not-allowed"})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == ErrorCode.VALIDATION_ERROR
    with SessionLocal() as db:
        assert db.scalars(select(RuntimeSetting)).all() == []


def test_credential_keys_are_not_in_the_whitelist():
    """白名单里不该出现任何凭据类键。"""
    for key in ("model_api_key", "secrets_key", "database_url", "bootstrap_admin_api_key"):
        assert key not in runtime_config.WHITELIST


def test_every_whitelisted_key_exists_in_settings():
    """白名单里的键必须在 `Settings` 里有同名字段，否则没有「环境变量 / 默认值」这一层。"""
    assert set(runtime_config.WHITELIST) <= set(Settings.model_fields)


def test_value_type_is_enforced(client, runtime_settings_enabled):
    """类型必须与白名单声明的一致：整数字段不接受字符串。"""
    response = client.put("/api/v1/runtime-settings/context_max_chars", json={"value": "64000"})
    assert response.status_code == 422, response.text


def test_out_of_range_value_is_rejected(client, runtime_settings_enabled):
    """越界的值一律 422。"""
    response = client.put("/api/v1/runtime-settings/max_tool_iterations", json={"value": 100000})
    assert response.status_code == 422, response.text


def test_max_tool_iterations_supports_2000_rounds(client, runtime_settings_enabled):
    """2000 轮是公开支持的上限：长任务（批量抓取、多文件落地）不止 500 轮。

    再高就回到 422——上限放宽不等于取消上限，死循环仍要能被拦住。
    """
    response = client.put("/api/v1/runtime-settings/max_tool_iterations", json={"value": 2000})
    assert response.status_code == 200, response.text
    assert runtime_config.get_setting("max_tool_iterations") == 2000

    too_many = client.put("/api/v1/runtime-settings/max_tool_iterations", json={"value": 2001})
    assert too_many.status_code == 422, too_many.text
    # 被拒的写入不改变已生效的值
    assert runtime_config.get_setting("max_tool_iterations") == 2000


# ---------------------------------------------------------------------------
# 6. 租户隔离与审计
# ---------------------------------------------------------------------------


def test_settings_are_isolated_between_tenants(client, runtime_settings_enabled, tenant_key):
    """A 租户改的值不影响 B 租户，B 租户也看不到 A 的行。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})

    other = tenant_key("tenant-runtime")
    headers = {"Authorization": f"Bearer {other}"}

    listing = client.get("/api/v1/runtime-settings", headers=headers)
    assert listing.status_code == 200, listing.text
    item = _items(listing.json())["context_max_chars"]
    assert item["has_value"] is False
    assert item["source"] == runtime_config.SOURCE_DEFAULT

    effective = client.get("/api/v1/runtime-settings/effective", headers=headers).json()
    value = _items(effective)["context_max_chars"]
    # 别的租户看到的是**全局默认值**（`settings.raw` 那一层）。
    # 注意不能写 `settings.context_max_chars`：开关打开后它是「当前租户的生效值」，
    # 这里要比的恰恰是「当前租户之外的值」。
    assert value["value"] == settings.raw.context_max_chars

    # 默认租户的值没被动过
    assert runtime_config.get_setting("context_max_chars") == 12345


def test_reading_another_tenant_does_not_poison_the_cache(client, runtime_settings_enabled):
    """按别的租户读一次，不能把「它没有覆盖」缓存下来挡住它自己的值。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})

    # 用别的租户 id 读一次：读不到别的租户的值（跨租户按「没有覆盖」处理）
    assert runtime_config.get_setting("context_max_chars", "tenant-elsewhere") == (settings.raw.context_max_chars)
    # 本租户的值仍然读得到
    assert runtime_config.get_setting("context_max_chars") == 12345


def test_another_tenant_cannot_write_over_this_tenant(client, runtime_settings_enabled, tenant_key):
    """B 租户写自己的行，不会碰到 A 租户的行。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})
    other = tenant_key("tenant-runtime-2")
    headers = {"Authorization": f"Bearer {other}"}

    response = client.put(
        "/api/v1/runtime-settings/context_max_chars",
        json={"value": 2000},
        headers=headers,
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        # 跨租户看一眼：两个租户各有一行，谁也没覆盖谁。
        rows = db.scalars(select(RuntimeSetting).execution_options(include_all_tenants=True)).all()
        assert {(row.tenant_id, row.key) for row in rows} == {
            ("default", "context_max_chars"),
            ("tenant-runtime-2", "context_max_chars"),
        }

    assert runtime_config.get_setting("context_max_chars") == 12345


def test_update_is_audited(client, runtime_settings_enabled):
    """改运行时配置是敏感操作：审计留痕，且不记值。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})

    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "runtime_settings.update")).all()
        assert len(logs) == 1
        entry = logs[0]
        assert entry.resource == "runtime-setting:context_max_chars"
        assert entry.detail["key"] == "context_max_chars"
        assert entry.actor.startswith("key:")
        # 审计里只有键与类型，没有值
        assert "12345" not in str(entry.detail)


def test_rejected_write_is_audited(client, runtime_settings_enabled):
    """被拒的写入也要留痕：谁试图把凭据写进这条路，本身就是需要记的事。"""
    client.put("/api/v1/runtime-settings/model_api_key", json={"value": "sk-nope"})

    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "runtime_settings.update")).all()
        assert len(logs) == 1
        assert logs[0].decision == "deny"


def test_viewer_cannot_write(client, runtime_settings_enabled, make_key):
    """写租户级运行时配置要 `write:policy`（admin 才有）。"""
    viewer = make_key("viewer")
    response = client.put(
        "/api/v1/runtime-settings/context_max_chars",
        json={"value": 12345},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403, response.text


def test_reader_can_list(client, runtime_settings_enabled):
    """只读角色能看配置状态（但看不到值）。"""
    response = client.get("/api/v1/runtime-settings")
    assert response.status_code == 200, response.text
    assert response.json()["enabled"] is True
    assert len(response.json()["items"]) == len(runtime_config.WHITELIST)


# ---------------------------------------------------------------------------
# 7. `settings` 代理：界面改的值要真的生效
#
# 代理是「让 30 多处 `settings.<键>` 读点不必逐个改」的实现手段，
# 所以它本身必须守住三条边界：
# 开关关着时**逐字节等价于**原来的 `Settings`；
# 开着时白名单键读**当前租户**的生效值；
# 白名单外的键（凭据等）永远读 `Settings`。
# ---------------------------------------------------------------------------


def test_settings_proxy_is_transparent_when_disabled(monkeypatch):
    """开关默认关：`settings.X` 与 `settings.raw.X` 完全一致。"""
    monkeypatch.setattr(settings, "runtime_settings_enabled", False)
    assert not settings.runtime_settings_enabled
    for key in runtime_config.WHITELIST:
        assert getattr(settings, key) == getattr(settings.raw, key)


def test_settings_proxy_reads_the_tenant_override(client, runtime_settings_enabled):
    """开着时：界面改的值直接体现在 `settings.<键>` 上（不必重启、不必改读点）。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})

    assert settings.context_max_chars == 12345
    # 全局那一层没被动过
    assert settings.raw.context_max_chars != 12345


def test_settings_proxy_keeps_non_whitelisted_keys_on_settings(client, runtime_settings_enabled):
    """白名单外的键（凭据类）永远读 `Settings`，界面改不到也不该被代理拦。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 12345})

    assert settings.model_name == settings.raw.model_name
    assert settings.secrets_key == settings.raw.secrets_key


def test_settings_proxy_recomputes_derived_values(client, runtime_settings_enabled):
    """派生值按**覆盖后**的输入键重算，不是读 `Settings` 上的旧属性。"""
    client.put("/api/v1/runtime-settings/context_max_chars", json={"value": 30000})

    # 30000 - 16000 = 14000 < 下限 20000 → 上限取下限
    assert settings.system_prompt_limit == 20000
    # 而全局那一层的派生值还是按 64000 算的
    assert settings.raw.system_prompt_limit == 48000


def test_settings_proxy_survives_a_broken_read_layer(client, runtime_settings_enabled, monkeypatch):
    """读取层不可用时退回默认值：配置读不到不该把请求带崩。"""

    def boom(*args, **kwargs):
        raise RuntimeError("db is gone")

    monkeypatch.setattr(runtime_config, "get_setting", boom)
    assert settings.context_max_chars == settings.raw.context_max_chars


# ---------------------------------------------------------------------------
# 工具开关：改一个布尔值就能让一组工具出现（不用重启）
# ---------------------------------------------------------------------------


def test_skill_switch_registers_skill_tools(client, monkeypatch):
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    monkeypatch.setattr(settings, "skill_manager_tools_enabled", False)

    def tool_names() -> set[str]:
        items = client.get("/api/v1/tools", params={"limit": 200}).json()["items"]
        return {item["name"] for item in items}

    assert "skill.list" not in tool_names()

    response = client.put("/api/v1/runtime-settings/skill_manager_tools_enabled", json={"value": True})
    assert response.status_code == 200, response.text

    assert {"skill.list", "skill.install"} <= tool_names()


def test_browser_switch_registers_browser_tools(client, monkeypatch):
    pytest.importorskip("octop_browser")
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    monkeypatch.setattr(settings, "browser_enabled", False)

    response = client.put("/api/v1/runtime-settings/browser_enabled", json={"value": True})
    assert response.status_code == 200, response.text

    names = {item["name"] for item in client.get("/api/v1/tools", params={"limit": 200}).json()["items"]}
    assert {"browser.navigate", "browser.screenshot"} <= names


def test_skill_switch_off_does_not_register(client, monkeypatch):
    """把开关设成关时，同步那一步必须空转——否则一组写数据库的工具会被注册出来。"""
    monkeypatch.setattr(settings, "runtime_settings_enabled", True)
    monkeypatch.setattr(settings, "skill_manager_tools_enabled", False)

    response = client.put("/api/v1/runtime-settings/skill_manager_tools_enabled", json={"value": False})
    assert response.status_code == 200, response.text

    names = {item["name"] for item in client.get("/api/v1/tools", params={"limit": 200}).json()["items"]}
    assert "skill.list" not in names
