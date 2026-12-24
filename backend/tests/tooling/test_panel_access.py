from app.db.session import SessionLocal
from app.models.entities import PolicyRule
from app.services.governance.policy import PolicyEngine


def test_panel_rules_are_reversible_and_agent_specific(client, agent, echo_tool):
    aid = agent["id"]
    url = f"/api/v1/agents/{aid}/tool-access"
    for effect in ["allow", "deny", "allow"]:
        change = {"effect": effect, "tools": ["echo", "echo", "*", "missing"]}
        assert client.put(url, json=change).json() == ["echo"]
        assert client.put(url, json=change).json() == []
        with SessionLocal() as db:
            assert PolicyEngine(db).evaluate(agent_id=aid, tool_name="echo").effect == effect
            assert db.query(PolicyRule).filter_by(agent_id=aid, enabled=True).count() == 1


def test_panel_never_overwrites_independent_denial(client, agent, echo_tool):
    aid = agent["id"]
    client.post("/api/v1/policy-rules", json={"agent_id": aid, "effect": "deny", "tool_name": "echo"})
    response = client.put(f"/api/v1/agents/{aid}/tool-access", json={"effect": "allow", "tools": ["echo"]})
    assert response.json() == []
    with SessionLocal() as db:
        assert not PolicyEngine(db).evaluate(agent_id=aid, tool_name="echo").allowed
        assert not db.query(PolicyRule).filter_by(agent_id=aid, effect="allow").count()
