from app.models.entities import ToolDefinition
from app.services.governance.policy import PolicyEngine


def test_preview_controls_are_isolated_only_for_builtin_tools():
    engine = PolicyEngine(None)
    for name in ("workspace.preview.status", "workspace.preview.stop"):
        assert engine.tool_has_directory_isolation(ToolDefinition(name=name, execution_type="builtin"))
        assert not engine.tool_has_directory_isolation(ToolDefinition(name=name, execution_type="http"))


def test_repeat_authorization_reuses_rule(client, agent, allow_echo):
    response = client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "echo",
            "effect": "allow",
            "note": "测试放行",
        },
    )
    assert response.json()["id"] == allow_echo["id"]
