import pytest

from app.db.session import SessionLocal
from app.models.entities import ToolArtifact


def test_chat_search_is_agent_and_tenant_scoped(client, agent, conversation, tenant_key):
    path = f"/api/v1/agents/{agent['id']}/messages/search"
    client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "核对 Budget 数据"})
    hits = client.get(path, params={"q": "核"}).json()
    assert hits and all(h["conversation_id"] == conversation["id"] for h in hits)
    assert client.get(path, params={"q": "budget"}).json()
    assert client.get(path, params={"q": "%"}).json() == []
    assert client.get(path, params={"q": "核", "offset": 25}).json() == []
    assert client.get(path, params={"q": "核", "offset": -1}).status_code == 422
    assert client.get("/api/v1/agents/other/messages/search", params={"q": "核"}).json() == []
    headers = {"Authorization": f"Bearer {tenant_key('chat-search-other')}"}
    assert client.get(path, params={"q": "核"}, headers=headers).json() == []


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
    client,
    conversation,
    tenant_key,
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
        "memory": memory["id"],
        "document": document["id"],
    }
    assert all("采购上限" in hit["excerpt"] for hit in hits)
    assert client.get("/api/v1/search", params={"q": "policy"}).json()[0]["id"] == document["id"]
    assert client.get(root).json()["name"] == "Finance"
    assert client.get(document_path).json()["name"] == "Policy.pdf"
    assert client.get(memory_path).json()["id"] == memory["id"]
    assert client.get(f"/api/v1/knowledge-bases/{other_base['id']}/documents/{document['id']}").status_code == 404
    headers = {"Authorization": f"Bearer {tenant_key('search-documents-other')}"}
    assert client.get("/api/v1/search", params={"q": "采购上限"}, headers=headers).json() == []
    for path in (root, document_path, memory_path):
        assert client.get(path, headers=headers).status_code == 404


def test_workspace_search_artifacts_only_uses_visible_metadata(client, tenant_key):
    with SessionLocal() as db:
        artifact = ToolArtifact(
            tenant_id="default",
            invocation_id="invocation",
            run_id="run",
            tool_name="report_generator",
            path="exports/quarterly_2026.txt",
            size_bytes=12,
            sha256="0" * 64,
        )
        db.add(artifact)
        db.flush()
        artifact_id = artifact.id
        db.commit()

    for query in ("QUARTERLY", "report_generator", "_2026"):
        hits = client.get("/api/v1/search", params={"q": query}).json()
        assert [(hit["kind"], hit["id"], hit["excerpt"]) for hit in hits] == [
            ("artifact", artifact_id, "report_generator"),
        ]
    assert client.get("/api/v1/search", params={"q": "%_"}).json() == []
    path = f"/api/v1/artifacts/{artifact_id}"
    assert client.get(path).json()["path"] == "exports/quarterly_2026.txt"
    headers = {"Authorization": f"Bearer {tenant_key('artifact-search-other')}"}
    assert client.get("/api/v1/search", params={"q": "quarterly"}, headers=headers).json() == []
    assert client.get(path, headers=headers).status_code == 404
