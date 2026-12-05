"""M2：捕获与后台提炼的接线（提炼算法本身由 prism_memory 的测试覆盖）。"""

import pytest

from app.core.config import settings
from app.services.memory_store import extract_worker
from app.services.memory_store.library import open_memory


def _raw_contents(tenant_id: str, agent_id: str) -> list[str]:
    with open_memory(tenant_id, agent_id) as memory:
        return [event.content for event in memory.list_raw(limit=50)]


@pytest.fixture(autouse=True)
def _reset_worker():
    extract_worker.reset()
    yield
    extract_worker.reset()


def test_capture_writes_raw_events(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "memory_capture_enabled", True)
    monkeypatch.setattr(settings, "memory_extract_enabled", False)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "我们统一用深色主题"},
    )
    assert response.status_code == 200, response.text
    assert any("深色主题" in text for text in _raw_contents("default", agent["id"]))


def test_capture_is_off_by_default(client, agent, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "默认不该落证据"},
    )
    assert _raw_contents("default", agent["id"]) == []


def test_extraction_without_usable_model_degrades(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "memory_capture_enabled", True)
    monkeypatch.setattr(settings, "memory_extract_enabled", False)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "记住：项目用深色主题"},
    )

    # mock provider 返回的不是提炼 JSON；库应当降级成 failure_reason，而不是抛异常。
    result = extract_worker.run_extraction(
        tenant_id="default",
        agent_id=agent["id"],
        session_id=conversation["id"],
        model="gpt-4o-mini",
    )
    assert isinstance(result, dict)
    assert result.get("candidates", 0) == 0


def test_enqueue_drains_without_blocking(client, agent, conversation, monkeypatch):
    monkeypatch.setattr(settings, "memory_capture_enabled", True)
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "记一下：发布前要跑全量"},
    )
    assert extract_worker.enqueue(
        tenant_id="default",
        agent_id=agent["id"],
        session_id=conversation["id"],
        model="gpt-4o-mini",
    )
    extract_worker.drain(timeout=60)


def test_memory_flags_are_runtime_configurable():
    """捕获/提炼开关必须能按租户热改，而不是只能改环境变量重启。"""
    from app.core import runtime_config

    keys = {"memory_capture_enabled", "memory_extract_enabled", "memory_extract_model"}
    assert keys <= set(runtime_config.WHITELIST)
    assert runtime_config.WHITELIST["memory_capture_enabled"].value_type == "bool"
    assert runtime_config.get_setting("memory_capture_enabled") is False
