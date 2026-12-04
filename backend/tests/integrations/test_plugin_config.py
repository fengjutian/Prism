"""插件的「每 Agent 配置」：校验、落库、随调用下发。

两条性质值得单独守：

1. 配置**不是**工具参数——模型看不到它，也不经过 input_schema 校验；
2. 配置进不了插件，就等于没做——这里用真实子进程验证它确实到了插件手里。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.models.entities import ToolDefinition
from app.services.integrations import plugin_config, plugins
from app.services.tooling import tool_executor

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}

# 把收到的 config 原样回传，用来验证配置确实进了信封。
CONFIG_ECHO_PLUGIN = """
import json, sys
request = json.loads(sys.stdin.readline())
print(json.dumps({"ok": True, "result": {
    "config": request.get("config") or {},
    "agent_id": request.get("agent_id"),
    "text": (request.get("arguments") or {}).get("text", ""),
}}, ensure_ascii=False))
"""

CONFIG_FIELDS = [
    {"name": "prefix", "type": "text", "label": "前缀", "default": "你好", "max_length": 20},
    {"name": "style", "type": "select", "options": ["plain", "loud"], "default": "plain"},
    {"name": "count", "type": "number", "default": 1},
    {"name": "flag", "type": "boolean", "default": True},
    {"name": "token", "type": "text", "label": "令牌", "required": True},
]

DEFAULTS = {"prefix": "你好", "style": "plain", "count": 1, "flag": True}


@pytest.fixture
def plugin_dir(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(settings, "plugin_dir", str(root))
    directory = root / "greeter"
    directory.mkdir()
    (directory / "main.py").write_text(CONFIG_ECHO_PLUGIN, encoding="utf-8")
    (directory / "plugin.json").write_text(
        json.dumps(
            {
                "id": "greeter",
                "version": "1.1.0",
                "description": "配置回显",
                "input_schema": SCHEMA,
                "command": [sys.executable, "main.py"],
                "config_fields": CONFIG_FIELDS,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return root


def _config_url(agent_id: str) -> str:
    return "/api/v1/tools/plugins/greeter/config"


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------


def test_defaults_come_from_manifest(plugin_dir):
    spec = plugins.find_plugin("greeter")
    assert spec is not None
    assert spec.default_config() == DEFAULTS


def test_validate_rejects_unknown_field(plugin_dir):
    spec = plugins.find_plugin("greeter")
    assert spec is not None
    with pytest.raises(Exception) as excinfo:
        plugin_config.validate_config(spec, {"nope": "x"})
    assert excinfo.value.status_code == 422  # type: ignore[attr-defined]


def test_validate_requires_missing_required_field(plugin_dir):
    spec = plugins.find_plugin("greeter")
    assert spec is not None
    with pytest.raises(Exception):
        plugin_config.validate_config(spec, {"prefix": "hi"})
    ok = plugin_config.validate_config(spec, {"token": "t"})
    assert ok["token"] == "t"


@pytest.mark.parametrize(
    "values",
    [
        {"token": "t", "count": "1"},
        {"token": "t", "flag": "yes"},
        {"token": "t", "style": "shout"},
        {"token": "t", "prefix": "x" * 21},
    ],
)
def test_validate_rejects_wrong_types(plugin_dir, values):
    spec = plugins.find_plugin("greeter")
    assert spec is not None
    with pytest.raises(Exception):
        plugin_config.validate_config(spec, values)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def test_get_config_returns_defaults(client, agent, plugin_dir):
    response = client.get(_config_url(agent["id"]), params={"agent_id": agent["id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["config"] == DEFAULTS
    assert [field["name"] for field in body["fields"]] == [
        "prefix",
        "style",
        "count",
        "flag",
        "token",
    ]


def test_put_config_persists(client, agent, plugin_dir):
    payload = {"config": {"token": "secret", "prefix": "喂", "count": 2}}
    response = client.put(
        _config_url(agent["id"]),
        params={"agent_id": agent["id"]},
        json=payload,
    )
    assert response.status_code == 200, response.text
    assert response.json()["config"]["prefix"] == "喂"
    assert response.json()["config"]["token"] == "secret"

    again = client.get(_config_url(agent["id"]), params={"agent_id": agent["id"]})
    assert again.json()["config"]["prefix"] == "喂"


def test_put_config_rejects_unknown_field(client, agent, plugin_dir):
    response = client.put(
        _config_url(agent["id"]),
        params={"agent_id": agent["id"]},
        json={"config": {"token": "t", "nope": 1}},
    )
    assert response.status_code == 422, response.text


def test_put_config_requires_required_field(client, agent, plugin_dir):
    response = client.put(
        _config_url(agent["id"]),
        params={"agent_id": agent["id"]},
        json={"config": {"prefix": "hi"}},
    )
    assert response.status_code == 422, response.text


def test_delete_config_restores_defaults(client, agent, plugin_dir):
    client.put(
        _config_url(agent["id"]),
        params={"agent_id": agent["id"]},
        json={"config": {"token": "t", "prefix": "改过"}},
    )
    removed = client.delete(_config_url(agent["id"]), params={"agent_id": agent["id"]})
    assert removed.status_code == 204, removed.text

    body = client.get(_config_url(agent["id"]), params={"agent_id": agent["id"]}).json()
    assert body["config"] == DEFAULTS


def test_viewer_cannot_write_config(client, agent, plugin_dir, make_key):
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    response = client.put(
        _config_url(agent["id"]),
        params={"agent_id": agent["id"]},
        json={"config": {"token": "t"}},
    )
    assert response.status_code == 403, response.text


def test_config_for_unknown_plugin_is_404(client, agent, plugin_dir):
    response = client.get(
        "/api/v1/tools/plugins/nope/config", params={"agent_id": agent["id"]}
    )
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# 下发
# ---------------------------------------------------------------------------


def test_config_reaches_the_plugin_process(plugin_dir):
    tool = ToolDefinition(
        name="greeter",
        execution_type="plugin",
        timeout_seconds=10,
        config={"plugin": "greeter"},
    )
    result = asyncio.run(
        tool_executor.execute_tool(
            tool,
            {"text": "hi"},
            tool_config={"prefix": "喂", "count": 3},
            agent_id="agent-1",
        )
    )
    assert result["config"] == {"prefix": "喂", "count": 3}
    assert result["agent_id"] == "agent-1"
    assert result["text"] == "hi"


def test_plugin_without_config_gets_empty_envelope(plugin_dir):
    tool = ToolDefinition(
        name="greeter",
        execution_type="plugin",
        timeout_seconds=10,
        config={"plugin": "greeter"},
    )
    result = asyncio.run(tool_executor.execute_tool(tool, {"text": "hi"}))
    assert result["config"] == {}
