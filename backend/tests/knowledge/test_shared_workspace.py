import fakeredis
import pytest

from app.core.errors import AppError
from app.services.knowledge_base import shared_workspace as shared
from app.services.knowledge_base.embeddings import LocalHashEmbedding
from app.services.knowledge_base.managed_index import ManagedIndex
from app.services.knowledge_base.page_connectors import page_records


def test_shared_workspace(tmp_path, monkeypatch):
    server = fakeredis.FakeServer()
    monkeypatch.setattr(shared, "_redis", lambda _: fakeredis.FakeRedis(server=server))
    path = tmp_path / "index.db"
    local = ManagedIndex(path, "t", "b")
    provider = LocalHashEmbedding()
    local.put("a", "travel", "ref")
    first = local.build(provider)
    local.activate(first)
    local.put("a", "travel policy", "ref")
    second = local.build(provider)
    version = shared.publish(path, "t", "b", "new")
    with pytest.raises(AppError) as error, shared.shared_workspace("t", "b") as stale:
        stale.activate(second)
        with shared.shared_workspace("t", "b") as other:
            other.activate(second)
    assert error.value.status_code == 409
    with pytest.raises(AppError):
        shared.publish(path, "t", "b", version)
    auth = {"principals": {"reader"}, "base_readers": {"reader"}}
    with shared.shared_workspace("t", "b") as replica:
        assert replica.search("travel", provider, **auth)[0]["generation"] == second
    stale_path = tmp_path / "stale.db"
    stale_path.write_bytes(path.read_bytes())
    local.put("a", "travel policy", "ref", [])
    current = shared._redis("").hget(shared._key("t", "b"), "revision").decode()
    revision = shared.publish(path, "t", "b", current)
    with pytest.raises(AppError):
        shared.publish(stale_path, "t", "b", revision)
    with shared.shared_workspace("t", "b") as replica:
        assert not replica.search("travel", provider, **auth)
    with pytest.raises(AppError), shared.shared_workspace("other", "b"):
        pytest.fail("unexpected access")
    local.db.close()


@pytest.mark.parametrize(
    "kind,host,payload",
    [
        ("sharepoint", "graph.microsoft.com", {"canvasLayout": {"webparts": [{"innerHtml": "<p>policy</p>"}]}}),
        ("confluence", "api.atlassian.com", {"body": {"storage": {"value": "<p>policy</p>"}}}),
        ("feishu", "open.feishu.cn", {"code": 0, "data": {"content": "policy"}}),
    ],
)
def test_page_connectors(monkeypatch, kind, host, payload):
    monkeypatch.setenv("KNOWLEDGE_SOURCE_TOKEN", "example")
    monkeypatch.setenv("KNOWLEDGE_PAGE_IDS", '["123"]')
    monkeypatch.setenv("KNOWLEDGE_PAGE_READERS", '["role:admin"]')
    monkeypatch.setenv("KNOWLEDGE_SHAREPOINT_SITE_ID", "site,abc")
    monkeypatch.setenv("KNOWLEDGE_CONFLUENCE_CLOUD_ID", "cloud")

    def fetch(url, token):
        assert url.startswith("https://" + host + "/") and "123" in url and token == "example"
        return payload

    assert page_records(kind, fetch) == [{"id": "123", "content": "policy", "readers": ["role:admin"]}]
    monkeypatch.setenv("KNOWLEDGE_PAGE_READERS", "null")
    with pytest.raises(ValueError):
        page_records(kind, fetch)
