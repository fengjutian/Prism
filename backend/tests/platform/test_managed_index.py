import pytest

from app.evals.quality_gate import retrieval_metrics
from app.services.knowledge_base.embeddings import LocalHashEmbedding
from app.services.knowledge_base.managed_index import ManagedIndex


@pytest.fixture
def index(tmp_path):
    store = ManagedIndex(tmp_path / "index.db", "tenant", "base")
    yield store
    store.db.close()


def test_sync(index, tmp_path):
    file = tmp_path / "doc.txt"
    file.write_text("v1")
    assert index.sync_file("a", file) == "pulled"
    index.put("a", "v2", file.as_uri())
    assert index.sync_file("a", file) == "pushed"
    assert file.read_text() == "v2"
    file.write_text("external")
    index.put("a", "local", file.as_uri())
    with pytest.raises(ValueError, match="Conflicting"):
        index.sync_file("a", file)
    assert file.read_text() == "external"


def test_revision_access(index):
    p = LocalHashEmbedding()
    auth = {"principals": {"reader"}, "base_readers": {"reader"}}
    first = index.put("a", "lunar mission", "source")
    old = index.build(p)
    index.activate(old)
    assert index.search("lunar", p, **auth)[0]["revision"] == first
    assert not index.search("lunar", p, principals={"reader"}, base_readers=set())
    index.put("a", "private", "source", [])
    index.activate(old)
    assert not index.search("lunar", p, **auth)
    index.put("a", None, "source")
    assert not index.search("lunar", p, **auth)


def test_migration(index, monkeypatch):
    p = LocalHashEmbedding()
    auth = {"principals": {"reader"}, "base_readers": {"reader"}}
    index.put("a", "lunar mission", "source")
    old = index.build(p)
    index.activate(old)
    with monkeypatch.context() as patch:
        patch.setattr(p, "embed", lambda _: pytest.fail("unchanged text embedded twice"))
        index.build(p)
    new = LocalHashEmbedding()
    new.name = "new-model"
    staged = index.build(new)
    with pytest.raises(ValueError, match="matching"):
        index.search("lunar", new, **auth)
    index.activate(staged)
    assert index.search("lunar", new, **auth)[0]["generation"] == staged
    index.activate(old)
    assert index.search("lunar", p, **auth)[0]["generation"] == old


def test_quality_gate(index):
    p = LocalHashEmbedding()
    corpus = {
        "travel": "travel reimbursement receipts",
        "leave": "annual leave approval",
        "pay": "monthly payroll deposit",
        "restricted": "annual leave approval",
    }
    for doc, body in corpus.items():
        index.put(doc, body, doc, ["admin"] if doc == "restricted" else None)
    index.activate(index.build(p))
    labels = {"travel reimbursement": {"travel"}, "annual leave": {"leave"}, "payroll": {"pay"}}
    ranked = {
        q: [h["doc"] for h in index.search(q, p, principals={"staff"}, base_readers={"staff"})] for q in labels
    }
    assert all("restricted" not in hits for hits in ranked.values())
    assert retrieval_metrics(labels, ranked, 1) == {"recall_at_k": 1, "mrr_at_k": 1}
    assert retrieval_metrics(labels, {}, 1)["recall_at_k"] == 0
