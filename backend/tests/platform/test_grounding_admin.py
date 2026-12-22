from datetime import UTC, datetime, timedelta

from app.core.authority_manifest import AuthorityEntry
from app.core.config import settings
from app.core.request_context import principal_var
from app.core.security import READ, Principal
from app.db.session import SessionLocal
from app.models.entities import KnowledgeDocument
from app.models.grounding_records import GroundingIncident, SourceLink
from app.services.grounding.authority import authority_check, digest, reference
from app.services.grounding.checks import numeric_error
from app.services.grounding.quality import TARGETS, quality_metrics
from app.services.memory_store.library import LibraryStore


def test_computations():
    assert not numeric_error("(12+8)×3=60", "12 8 3")
    assert not numeric_error("0.1+0.2=0.3", "0.1 0.2")
    assert not numeric_error("100×15%=15", "100 15%")
    assert not numeric_error("2^3=8", "2 3")
    assert numeric_error("2^99=8", "2 99") == "calculation"
    assert numeric_error("12/0=0", "12 0") == "calculation"
    assert numeric_error("2+3=5=6", "2 3") == "calculation"
    assert numeric_error("2+3=5", "2") == "number"


def test_effective_version_and_memory(client, agent, conversation, monkeypatch):
    root = "/api/v1/knowledge-bases"
    base = client.post(root, json={"name": "Policy"}).json()["id"]
    policy = "预算管理的第一条原则是先冻结非必要支出"
    doc = client.post(root + "/" + base + "/documents", json={"name": "policy", "content": policy}).json()["id"]
    now = datetime.now(UTC)
    entry = AuthorityEntry(
        family="policy",
        document=doc,
        revision=1,
        sha256=digest(policy),
        starts=now - timedelta(days=2),
        ends=now + timedelta(days=2),
    )
    later = entry.model_copy(update={"document": "new", "revision": 2, "starts": now + timedelta(days=1)})
    monkeypatch.setattr(settings, "grounding_authority", {"default": {base: [entry, later]}})
    assert authority_check(base, doc, digest(policy), entry.starts) == "policy@1"
    assert not authority_check(base, doc, digest(policy), later.starts)
    assert not authority_check(base, doc, digest(policy), entry.ends)
    assert not authority_check(base, doc, digest("edited"))
    token = principal_var.set(Principal(key_id="test", name="test", role="admin", permissions=frozenset({READ})))
    try:
        with SessionLocal() as db:
            ref = reference(db, {"base_id": base, "document_id": doc})
            assert ref and ref["version"] == "policy@1"
            db.add(SourceLink(run_id="run1", conversation_id=conversation["id"], sources=[ref]))
            store = LibraryStore(db, "default")
            item = store.save(policy, agent_id=agent["id"], source_conversation_id=conversation["id"])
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


def test_release_gate(client, agent, monkeypatch, make_key):
    aid = agent["id"]
    url = "/api/v1/agents/" + aid
    vid = client.post(url + "/versions", json={"label": "baseline"}).json()["id"]
    quality = "/api/v1/grounding/quality/" + aid
    monkeypatch.setattr(settings, "grounding_release_agents", {"default": [aid]})

    def publish():
        return client.post(url + "/releases", json={"version_id": vid})

    assert publish().status_code == 409
    counts = {d: 100 for _, d, _, _ in TARGETS.values()}
    counts.update({n: 100 if direction == "min" else 0 for n, _, _, direction in TARGETS.values()})
    for name, (n, _, _, direction) in TARGETS.items():
        data = {**counts, n: 0 if direction == "min" else 100}
        if n == "hallucinations" or n == "checked":
            data["supported"] = 0
        assert name in quality_metrics(data)[1]
    report = quality + "/" + vid
    assert client.post(report, json={**counts, "correct_tools": 99}).json()["failed"] == ["tool_grounding"]
    assert publish().status_code == 409
    assert client.post(report, json=counts).json()["failed"] == []
    assert publish().status_code == 201
    assert len(client.get(quality).json()) == 2
    client.headers["Authorization"] = f"Bearer {make_key('developer')}"
    assert client.post(report, json=counts).status_code == 403


def test_incidents(client, conversation, make_key):
    rid = client.post(
        "/api/v1/conversations/" + conversation["id"] + "/messages", json={"content": "hello"}
    ).json()["run_id"]
    with SessionLocal() as db:
        db.add(GroundingIncident(run_id=rid, outcome="rejected"))
        db.commit()
    root = "/api/v1/grounding/incidents"
    assert client.get(root).json()[0]["run_id"] == rid
    url = root + "/" + rid
    assert client.post(url, json={"revision": 1, "note": "check", "status": "reviewing"}).status_code == 200
    assert client.post(url, json={"revision": 1, "note": "stale", "status": "resolved"}).status_code == 409
    assert client.post(url, json={"revision": 2, "note": "fixed", "status": "resolved"}).status_code == 200
    assert client.get(root + "?status=resolved").json()[0]["note"] == "fixed"
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    assert client.get(root).status_code == 403
