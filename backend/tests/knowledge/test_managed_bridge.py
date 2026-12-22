from app.core.config import settings
from app.core.request_context import principal_var
from app.core.security import READ, Principal
from app.db.session import SessionLocal
from app.services.conversations.conversation_knowledge import build_knowledge_block
from app.services.knowledge_base.embeddings import get_embedding_provider
from app.services.knowledge_base.managed_index import ManagedIndex


def test_managed_bridge(client, monkeypatch, tmp_path, make_key):
    base = client.post("/api/v1/knowledge-bases", json={"name": "managed"}).json()["id"]
    root = f"/api/v1/knowledge-bases/{base}"
    path = tmp_path / "store.db"
    store = ManagedIndex(path, "default", base)
    monkeypatch.setattr(settings, "knowledge_workspaces", {"default": {base: str(path)}})
    store.put("policy", "travel reimbursement 450", "manual", ["role:admin"])
    gen = store.build(get_embedding_provider())
    assert client.get(root + "/managed-index").json()[0]["active"] is False
    assert client.post(root + f"/managed-index/{gen}").status_code == 200
    assert client.post(root + "/managed-index/999").status_code == 409

    def search():
        return client.post(root + "/search", json={"query": "travel reimbursement"}).json()["hits"]

    assert "450" in search()[0]["text"]

    def chat():
        token = principal_var.set(
            Principal(key_id="test", name="test", role="admin", permissions=frozenset({READ}))
        )
        try:
            with SessionLocal() as db:
                return build_knowledge_block(
                    db, knowledge_base_ids=[base], agent_id="a", query="travel reimbursement"
                )
        finally:
            principal_var.reset(token)

    assert "450" in chat().text
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    assert not search()
    assert client.post(root + f"/managed-index/{gen}").status_code == 403
    store.put("policy", "travel reimbursement 450", "manual", [])
    assert "450" not in chat().text
    store.db.close()
