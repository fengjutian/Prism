from app.core.request_context import principal_var
from app.core.security import READ, Principal
from app.db.session import SessionLocal
from app.models.entities import KnowledgeDocument, Run, RunEvent
from app.services.grounding.authority import digest
from app.services.grounding.checks import numeric_error
from app.services.memory_store.library import LibraryStore


def test_verbal_steps():
    assert not numeric_error("先12加8得20，再乘以3得到60。", "12 8 3")
    assert numeric_error("先12加8得21，再乘以3得到63。", "12 8 3 21 63") == "calculation"
    assert numeric_error("12减去3等于9", "12 9") == "number"
    assert numeric_error("12加-3得9", "12 3") == "number"
    assert numeric_error("12除以0得1", "12 0 1") == "calculation"
    quote = "a是奇数，b是偶数"
    assert not numeric_error("因为a是奇数，b是偶数，所以a+b是奇数。", quote)
    assert numeric_error("因为a是奇数，b是偶数，所以a乘b是奇数。", quote) == "calculation"
    assert numeric_error("因为a是奇数，b是奇数，所以a+b是偶数。", quote) == "calculation"


def test_legacy_recall_without_link(client, agent, conversation):
    url = "/api/v1/knowledge-bases"
    base = client.post(url, json={"name": "Archive"}).json()["id"]
    policy = "预算管理的第一条原则是先冻结非必要支出"
    doc = client.post(url + "/" + base + "/documents", json={"name": "policy", "content": policy}).json()["id"]
    cid = conversation["id"]
    token = principal_var.set(Principal(key_id="test", name="test", role="admin", permissions=frozenset({READ})))
    try:
        with SessionLocal() as db:
            citation = {"label": "F1", "base_id": base, "document_id": doc}
            db.add(Run(id="legacy", conversation_id=cid, agent_id=agent["id"], knowledge_citations=[citation]))
            claim = {"label": "F1", "verdict": "supported", "sha256": digest(policy)}
            db.add(
                RunEvent(
                    run_id="legacy",
                    seq=1,
                    type="knowledge.verification",
                    payload={"outcome": "corrected", "rounds": [[], [claim]]},
                )
            )
            store = LibraryStore(db, "default")
            item = store.save(policy, agent_id=agent["id"], source_conversation_id=cid)
            db.commit()

            def recalled():
                return {m.id for m in store.recall(policy, agent_id=agent["id"], limit=10)}

            assert item.id in recalled()
            db.get(KnowledgeDocument, doc).content = "changed"
            db.commit()
            assert item.id not in recalled()
            assert store.get(item.id)
    finally:
        principal_var.reset(token)
