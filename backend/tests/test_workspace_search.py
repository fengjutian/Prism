import pytest


def test_workspace_search_finds_agents_conversations_and_messages(client, agent, conversation):
    client.patch(f"/api/v1/agents/{agent['id']}", json={"name": "Budget agent"})
    base = f"/api/v1/conversations/{conversation['id']}"
    client.patch(base, json={"title": "Budget review"})
    response = client.post(f"{base}/messages", json={"content": "a" * 240 + " BUDGET check"})
    assert response.is_success

    response = client.get("/api/v1/search", params={"q": " budget "})
    assert response.status_code == 200, response.text
    hits = response.json()
    assert {item["kind"] for item in hits} == {"agent", "conversation", "message"}
    message = next(item for item in hits if item["kind"] == "message")
    assert message["excerpt"].startswith("…")
    assert "BUDGET" in message["excerpt"]
    assert message["conversation_id"] == conversation["id"]
    assert client.get(base).json()["id"] == conversation["id"]


def test_workspace_search_is_scoped_and_treats_wildcards_literally(
    client, conversation, tenant_key,
):
    base = f"/api/v1/conversations/{conversation['id']}"
    client.patch(base, json={"title": "Private plan"})
    client.post(f"{base}/messages", json={"content": "Private notes"})
    assert client.get("/api/v1/search", params={"q": "%_"}).json() == []
    headers = {"Authorization": f"Bearer {tenant_key('search-other')}"}
    assert client.get("/api/v1/search", params={"q": "private"}, headers=headers).json() == []
    assert client.get(base, headers=headers).status_code == 404


@pytest.mark.parametrize("query", ["", "  ", "x", "x" * 101])
def test_workspace_search_rejects_invalid_queries(client, query):
    assert client.get("/api/v1/search", params={"q": query}).status_code == 422
