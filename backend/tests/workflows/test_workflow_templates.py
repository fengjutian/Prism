"""Built-in workflow templates (market research pipeline)."""

from __future__ import annotations


def test_research_workflow_template_is_listed(client):
    response = client.get("/api/v1/workflow-templates")
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    template = next(item for item in items if item["id"] == "market-research")
    assert template["parameters"] == ["topic", "researcher_agent", "analyst_agent", "writer_agent"]
    nodes = template["spec"]["nodes"]
    assert 6 <= len(nodes) <= 50
    assert sum(1 for node in nodes if node["id"].startswith("research_")) == 6
    assert {node["kind"] for node in nodes} >= {"agent", "approval"}


def test_research_workflow_template_creates_a_valid_definition(client):
    response = client.post("/api/v1/workflow-templates/market-research/definitions")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "市场调研流水线"
    assert len(body["spec"]["nodes"]) <= 50
    assert any(node["kind"] == "approval" for node in body["spec"]["nodes"])
