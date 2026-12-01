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


def test_workspace_search_finds_memory_and_document_text(client, tenant_key):
    memory = client.post("/api/v1/memories", json={"content": "采购上限十万元"}).json()
    base = client.post("/api/v1/knowledge-bases", json={"name": "Finance"}).json()
    other_base = client.post("/api/v1/knowledge-bases", json={"name": "Other"}).json()
    root = f"/api/v1/knowledge-bases/{base['id']}"
    document = client.post(
        f"{root}/documents", json={"name": "Policy.pdf", "content": "审批采购上限后再发订单"}
    ).json()
    document_path = f"{root}/documents/{document['id']}"
    memory_path = f"/api/v1/memories/{memory['id']}"

    hits = client.get("/api/v1/search", params={"q": "采购上限"}).json()
    assert {hit["kind"]: hit["id"] for hit in hits} == {
        "memory": memory["id"], "document": document["id"],
    }
    assert all("采购上限" in hit["excerpt"] for hit in hits)
    assert client.get("/api/v1/search", params={"q": "policy"}).json()[0]["id"] == document["id"]
    assert client.get(root).json()["name"] == "Finance"
    assert client.get(document_path).json()["name"] == "Policy.pdf"
    assert client.get(memory_path).json()["id"] == memory["id"]
    assert client.get(
        f"/api/v1/knowledge-bases/{other_base['id']}/documents/{document['id']}"
    ).status_code == 404
    headers = {"Authorization": f"Bearer {tenant_key('search-documents-other')}"}
    assert client.get("/api/v1/search", params={"q": "采购上限"}, headers=headers).json() == []
    for path in (root, document_path, memory_path):
        assert client.get(path, headers=headers).status_code == 404
