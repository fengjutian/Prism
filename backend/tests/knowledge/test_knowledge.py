"""知识库：切块、向量化、检索、工具接入。"""

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import KnowledgeChunkTerm, KnowledgeChunkVectorBucket, ToolDefinition
from app.services.agents.runtime import agent_runtime as agent_runtime_module
from app.services.knowledge_base import knowledge
from app.services.knowledge_base.chunking import chunk_document, chunk_text
from app.services.knowledge_base.embeddings import LocalHashEmbedding, cosine
from app.services.knowledge_base.knowledge import KNOWLEDGE_TOOL_NAME, ensure_knowledge_tool
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall

DOC = """
预算管理的第一条原则是先冻结非必要支出。任何超过五万元的采购都需要财务复核。

项目排期方面，需求评审必须在开发开始前完成。延期超过三天的任务要升级到负责人。

服务器部署在杭州机房，灾备在深圳。所有线上变更必须走灰度发布。
""".strip()


def _create_base(client, name: str = "运维手册") -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _add_doc(client, base_id: str, name: str = "手册", content: str = DOC) -> dict:
    response = client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents",
        json={"name": name, "content": content},
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 切块与向量
# ---------------------------------------------------------------------------


def test_chunk_text_splits_long_text():
    chunks = chunk_text("这是一个句子。" * 300, size=200, overlap=20)
    assert len(chunks) > 1
    assert all(len(chunk) <= 200 for chunk in chunks)


def test_chunk_text_keeps_short_text_whole():
    assert chunk_text("很短的一段") == ["很短的一段"]


def test_chunk_text_empty():
    assert chunk_text("   ") == []


def test_chunk_document_groups_by_heading_and_list_item():
    groups = chunk_document("# 步骤\n1. 打开设置\n2. 保存配置\n", size=120, overlap=0)
    assert [group.reason for group in groups] == ["item", "item"]
    assert groups[0].section == "步骤"
    assert "打开设置" in groups[0].text
    assert "保存配置" not in groups[0].text
    assert "保存配置" in groups[1].text


def test_parent_text_deduplicates_chunk_overlap():
    text = "\n\n".join(
        [
            "第一段内容。" + "甲" * 60,
            "第二段内容。" + "乙" * 60,
            "第三段内容。" + "丙" * 60,
        ]
    )
    groups = chunk_document(text, size=100, overlap=20)
    assert len(groups) == 1
    assert len(groups[0].chunks) > 1
    assert groups[0].text.count("内容") == 3


def test_embeddings_are_deterministic_and_normalised():
    provider = LocalHashEmbedding()
    first = provider.embed(["预算 超支"])[0]
    second = provider.embed(["预算 超支"])[0]
    assert first == second
    norm = sum(value * value for value in first) ** 0.5
    assert abs(norm - 1.0) < 1e-6


def test_similar_text_scores_higher_than_unrelated():
    provider = LocalHashEmbedding()
    query, related, unrelated = provider.embed(
        ["预算超支怎么办", "预算管理的第一条原则是冻结非必要支出", "今天天气很好"]
    )
    assert cosine(query, related) > cosine(query, unrelated)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_create_and_list_knowledge_base(client):
    base = _create_base(client)
    assert base["chunk_count"] == 0
    assert base["embedding_model"] == "local-hash-v1"

    page = client.get("/api/v1/knowledge-bases").json()
    assert page["total"] == 1


def test_upload_document_creates_chunks(client):
    base = _create_base(client)
    document = _add_doc(client, base["id"])
    assert document["chunk_count"] >= 1

    documents = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents").json()
    assert documents["total"] == 1

    refreshed = client.get("/api/v1/knowledge-bases").json()["items"][0]
    assert refreshed["chunk_count"] == document["chunk_count"]


def test_search_returns_relevant_chunk_first(client):
    base = _create_base(client)
    _add_doc(client, base["id"])

    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        json={"query": "预算超支了怎么办"},
    )
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["count"] >= 1
    assert "预算" in body["hits"][0]["text"]


def test_search_returns_parent_passage_and_matched_child(client):
    base = _create_base(client)
    assert (
        client.patch(
            f"/api/v1/knowledge-bases/{base['id']}",
            json={"chunk_size": 120, "chunk_overlap": 0},
        ).status_code
        == 200
    )
    content = "# 预算\n第一段关于差旅报销。" + "甲" * 100 + "\n\n第二段关于采购审批。" + "乙" * 100
    document = _add_doc(client, base["id"], content=content)
    assert document["chunk_count"] >= 2

    hits = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        json={"query": "采购审批"},
    ).json()["hits"]
    assert hits
    hit = hits[0]
    assert hit["parent_seq"] == 0
    assert hit["parent_reason"] == "section"
    assert "差旅报销" in hit["text"]
    assert "采购审批" in hit["matched_text"]
    assert hit["matched_text"] != hit["text"]


def test_vector_index_recalls_without_keywords_beyond_scan_limit(client, monkeypatch):
    base = _create_base(client)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    docs = [(_add_doc(client, base["id"], content=text), text) for text in ("出差报销手册", "服务器部署指南")]
    target, target_text = max(docs, key=lambda item: item[0]["id"])
    query = "怎么核销费用"
    calls = []

    class SemanticProvider:
        name = "remote:test-vector-index"
        dimension = 2

        def embed(self, texts):
            calls.append(texts)
            return [[1.0, 0.0] if text in {query, target_text} else [-1.0, 0.0] for text in texts]

    monkeypatch.setattr(knowledge, "get_embedding_provider", SemanticProvider)
    monkeypatch.setattr(settings, "knowledge_max_scan_chunks", 1)
    monkeypatch.setattr(settings, "knowledge_ranking", "hybrid")
    rebuilt = client.post(root + "/reindex")
    assert rebuilt.status_code == 200, rebuilt.text
    calls.clear()

    def search(**extra):
        response = client.post(root + "/search", json={"query": query, "include_diagnostics": True, **extra})
        assert response.status_code == 200, response.text
        return response.json()

    result = search()
    assert calls == [[query]]
    assert result["diagnostics"]["scanned_chunks"] == 1
    assert result["diagnostics"]["indexed_candidates"] == 0
    assert result["diagnostics"]["vector_indexed_candidates"] == 1
    assert [hit["document_id"] for hit in result["hits"]] == [target["id"]]

    monkeypatch.setattr(settings, "knowledge_vector_candidate_limit", 0)
    assert search()["hits"] == []
    monkeypatch.setattr(settings, "knowledge_vector_candidate_limit", 100)
    assert search(filters={"source": "excluded"})["hits"] == []
    path = f"{root}/documents/{target['id']}"
    chunk_id = client.get(path + "/chunks").json()["items"][0]["id"]
    corrected = client.patch(f"{path}/chunks/{chunk_id}", json={"text": "无关资料"})
    assert corrected.status_code == 200, corrected.text
    assert search()["hits"] == []
    assert client.delete(path).status_code == 204
    with SessionLocal() as db:
        assert (
            db.query(KnowledgeChunkVectorBucket)
            .filter(KnowledgeChunkVectorBucket.chunk_id.in_([chunk_id, corrected.json()["id"]]))
            .count()
            == 0
        )


def test_keyword_index_recalls_beyond_scan_and_tracks_chunk_corrections(client, monkeypatch):
    base = _create_base(client)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    docs = [(_add_doc(client, base["id"], content=content), content) for content in ("接入手册", "部署说明")]
    target, keyword = max(docs, key=lambda item: item[0]["id"])
    path = f"{root}/documents/{target['id']}"
    chunk_id = client.get(path + "/chunks").json()["items"][0]["id"]
    monkeypatch.setattr(settings, "knowledge_max_scan_chunks", 1)

    def search(query, **extra):
        response = client.post(root + "/search", json={"query": query, "include_diagnostics": True, **extra})
        assert response.status_code == 200, response.text
        return response.json()

    result = search(keyword)
    assert result["diagnostics"]["scan_truncated"] is True
    assert result["diagnostics"]["scanned_chunks"] == 1
    assert result["diagnostics"]["indexed_candidates"] == 1
    assert result["hits"][0]["document_id"] == target["id"]
    assert search(keyword, filters={"category": "excluded"})["hits"] == []

    corrected = client.patch(f"{path}/chunks/{chunk_id}", json={"text": "联络电话"})
    assert corrected.status_code == 200, corrected.text
    new_id = corrected.json()["id"]
    assert search(keyword)["hits"] == []
    assert search("联络")["hits"][0]["document_id"] == target["id"]
    assert client.delete(path).status_code == 204
    with SessionLocal() as db:
        stale_terms = db.query(KnowledgeChunkTerm).filter(KnowledgeChunkTerm.chunk_id.in_([chunk_id, new_id]))
        assert stale_terms.count() == 0


def test_document_metadata_filters_before_scan_and_keeps_existing_chunks(client, monkeypatch):
    base = _create_base(client)
    other = _create_base(client, name="Other base")
    root = f"/api/v1/knowledge-bases/{base['id']}"
    documents = sorted(
        [_add_doc(client, base["id"], content="Budget approval policy") for _ in range(2)],
        key=lambda document: document["id"],
    )
    target = documents[-1]
    path = f"{root}/documents/{target['id']}"
    assert (
        client.patch(
            f"/api/v1/knowledge-bases/{other['id']}/documents/{target['id']}/metadata",
            json={"category": "Finance"},
        ).status_code
        == 404
    )
    changed = client.patch(path + "/metadata", json={"category": " Finance ", "source": "Handbook"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["category"] == "Finance"
    assert changed.json()["chunk_count"] == target["chunk_count"]

    monkeypatch.setattr(settings, "knowledge_max_scan_chunks", 1)
    baseline = client.post(root + "/search", json={"query": "Budget"}).json()
    assert baseline["hits"][0]["document_id"] == documents[0]["id"]
    filtered = client.post(
        root + "/search",
        json={
            "query": "Budget",
            "filters": {"category": "Finance", "source": "Handbook"},
        },
    ).json()
    assert [hit["document_id"] for hit in filtered["hits"]] == [target["id"]]
    assert client.patch(path + "/metadata", json={"category": ""}).json()["source"] == "Handbook"
    assert (
        client.post(
            root + "/search",
            json={
                "query": "Budget",
                "filters": {"category": "Finance"},
            },
        ).json()["count"]
        == 0
    )


def test_chunk_preview_and_correction_reembed_only_the_changed_chunk(client, monkeypatch):
    base = _create_base(client)
    other = _create_base(client, name="Other")
    document = _add_doc(client, base["id"], content="Original budget recommendation.\n\n" * 55)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    path = f"{root}/documents/{document['id']}"
    first_page = client.get(path + "/chunks", params={"limit": 1}).json()
    assert first_page["total"] > 1
    first = first_page["items"][0]
    second = client.get(path + "/chunks", params={"limit": 1, "offset": 1}).json()["items"][0]
    assert first["seq"] == 0 and second["seq"] == 1
    original_items = client.get(path + "/chunks").json()["items"]

    embed = LocalHashEmbedding.embed
    calls = []
    fail = True

    def capture(self, texts):
        calls.append(texts)
        if fail:
            raise AppError(ErrorCode.INTERNAL_ERROR, "provider unavailable", status_code=502)
        return embed(self, texts)

    monkeypatch.setattr(LocalHashEmbedding, "embed", capture)
    corrected_text = "Corrected audit protocol."
    endpoint = f"{path}/chunks/{first['id']}"
    wrong_base = f"/api/v1/knowledge-bases/{other['id']}/documents/{document['id']}/chunks/{first['id']}"
    assert client.patch(wrong_base, json={"text": corrected_text}).status_code == 404
    assert client.patch(endpoint, json={"text": " "}).status_code == 422
    assert client.patch(endpoint, json={"text": corrected_text}).status_code == 502
    assert client.get(path + "/chunks").json()["items"] == original_items
    fail = False
    response = client.patch(endpoint, json={"text": corrected_text})
    assert response.status_code == 200, response.text
    corrected = response.json()
    assert corrected["id"] != first["id"]
    assert corrected["seq"] == first["seq"]
    assert corrected["text"] == corrected_text
    assert calls == [[corrected_text], [corrected_text]]
    assert client.get(path + "/chunks").json()["items"] == [corrected, *original_items[1:]]
    assert client.get(f"{path}/passages/0", params={"chunk_id": first["id"]}).status_code == 404
    hits = client.post(root + "/search", json={"query": "audit protocol"}).json()["hits"]
    assert hits[0]["matched_text"] == corrected_text
    assert corrected_text in hits[0]["text"]


def test_knowledge_counts_and_passage_context(client, tenant_key):
    base = _create_base(client)
    path = f"/api/v1/knowledge-bases/{base['id']}"
    assert base["document_counts"]["total"] == 0
    document = _add_doc(client, base["id"], content="预算管理审批流程与支出核对。")
    base_page = client.get("/api/v1/knowledge-bases").json()
    assert base_page["items"][0]["document_counts"] == {
        "total": 1,
        "ready": 1,
        "pending": 0,
        "failed": 0,
        "updating": 0,
        "update_failed": 0,
    }
    assert client.get(path + "/documents?failed_only=true").json()["total"] == 0
    hit = client.post(path + "/search", json={"query": "预算管理"}).json()["hits"][0]
    assert hit["document_id"] == document["id"]
    passage_path = f"{path}/documents/{document['id']}/passages/{hit['seq']}"
    passages = client.get(passage_path).json()
    assert any(
        row["seq"] == hit["seq"] and row["text"] == hit["text"] and row["section"] == "" for row in passages
    )
    other_headers = {"Authorization": f"Bearer {tenant_key('other-passages')}"}
    assert client.get(passage_path, headers=other_headers).status_code == 404


def test_search_with_no_hits_returns_empty(client):
    base = _create_base(client)
    _add_doc(client, base["id"], content="服务器部署在杭州机房。")

    body = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search",
        json={"query": "zzzz"},
    ).json()
    assert body["count"] == 0


def test_delete_document_removes_chunks(client):
    base = _create_base(client)
    document = _add_doc(client, base["id"])

    assert client.delete(f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}").status_code == 204
    assert client.get(f"/api/v1/knowledge-bases/{base['id']}/documents").json()["total"] == 0
    assert client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "预算"}).json()["count"] == 0


def test_delete_knowledge_base(client):
    base = _create_base(client)
    _add_doc(client, base["id"])
    assert client.delete(f"/api/v1/knowledge-bases/{base['id']}").status_code == 204
    assert client.get("/api/v1/knowledge-bases").json()["total"] == 0


def test_knowledge_requires_write_permission(client, make_key):
    viewer = make_key("viewer")
    response = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "x"},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_knowledge_is_tenant_scoped(client, tenant_key):
    base = _create_base(client)
    other = tenant_key("tenant-b")
    page = client.get("/api/v1/knowledge-bases", headers={"Authorization": f"Bearer {other}"}).json()
    assert page["total"] == 0
    assert (
        client.get(
            f"/api/v1/knowledge-bases/{base['id']}/documents",
            headers={"Authorization": f"Bearer {other}"},
        ).status_code
        == 404
    )


def test_unknown_base_returns_404(client):
    assert client.post("/api/v1/knowledge-bases/missing/search", json={"query": "x"}).status_code == 404


# ---------------------------------------------------------------------------
# 工具接入
# ---------------------------------------------------------------------------


def test_knowledge_search_tool(client, agent, monkeypatch):
    base = _create_base(client)
    documents = [
        (_add_doc(client, base["id"], "Finance handbook", "预算制度甲：先冻结非必要支出。"), "财务", "手册"),
        (_add_doc(client, base["id"], "Operations handbook", "预算制度乙：联系项目部门。"), "运营", "手册"),
        (_add_doc(client, base["id"], "Finance memo", "预算制度丙：联系财务主管。"), "财务", "通知"),
    ]
    for document, category, source in documents:
        assert (
            client.patch(
                f"/api/v1/knowledge-bases/{base['id']}/documents/{document['id']}/metadata",
                json={"category": category, "source": source},
            ).status_code
            == 200
        )

    client.post(
        "/api/v1/tools",
        json={
            "name": "knowledge_search",
            "description": "检索知识库",
            "input_schema": {
                "type": "object",
                "properties": {
                    "knowledge_base_id": {"type": "string"},
                    "query": {"type": "string"},
                },
                "required": ["knowledge_base_id", "query"],
                "additionalProperties": False,
            },
        },
    )
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "knowledge_search", "effect": "allow"},
    )

    conversation = client.post(
        f"/api/v1/agents/{agent['id']}/conversations",
        json={
            "knowledge_base_ids": [base["id"]],
            "knowledge_filters": {"category": " 财务 ", "source": "手册"},
        },
    ).json()
    assert conversation["knowledge_filters"] == {"category": "财务", "source": "手册", "tags": []}

    class Scripted(ModelProvider):
        def __init__(self):
            self.replies = [
                ModelReply(
                    text="",
                    tool_calls=(
                        ToolCall(
                            id="call_1",
                            name="knowledge_search",
                            arguments={
                                "knowledge_base_id": base["id"],
                                "query": "预算超支",
                            },
                        ),
                    ),
                ),
                ModelReply(text="根据知识库，先冻结非必要支出。"),
            ]
            self.calls = []

        async def generate(self, *, model, messages, tools=None):
            self.calls.append(list(messages))
            return self.replies.pop(0)

        async def stream(self, *, model, messages, tools=None):
            yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))

    provider = Scripted()
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "预算超支怎么处理"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["content"].startswith("根据知识库")

    tool_message = provider.calls[-1][-1]
    assert tool_message["role"] == "tool"
    assert "预算制度甲" in tool_message["content"]
    assert "预算制度乙" not in tool_message["content"]
    assert "预算制度丙" not in tool_message["content"]
    assert "预算制度甲" not in provider.calls[0][0]["content"]
    assert "预算制度甲" in provider.calls[0][1]["content"]
    assert "预算制度乙" not in provider.calls[0][1]["content"]
    assert "预算制度丙" not in provider.calls[0][1]["content"]
    path = f"/api/v1/conversations/{conversation['id']}"
    fork = client.post(path + "/fork", json={})
    assert fork.status_code == 201, fork.text
    assert fork.json()["conversation"]["knowledge_filters"] == conversation["knowledge_filters"]
    cleared = client.patch(path, json={"knowledge_filters": {}})
    assert cleared.status_code == 200
    assert cleared.json()["knowledge_filters"] == {"category": "", "source": "", "tags": []}


@pytest.mark.parametrize("query", ["x"])
def test_knowledge_tool_without_base_returns_zero_hits(client, agent, monkeypatch, query):
    client.post(
        "/api/v1/tools",
        json={
            "name": "knowledge_search",
            "description": "检索知识库",
            "input_schema": {
                "type": "object",
                "properties": {
                    "knowledge_base_id": {"type": "string"},
                    "query": {"type": "string"},
                },
                "required": ["knowledge_base_id", "query"],
                "additionalProperties": False,
            },
        },
    )
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "knowledge_search", "effect": "allow"},
    )
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()

    class Scripted(ModelProvider):
        def __init__(self):
            self.replies = [
                ModelReply(
                    text="",
                    tool_calls=(
                        ToolCall(
                            id="call_1",
                            name="knowledge_search",
                            arguments={"knowledge_base_id": "missing", "query": query},
                        ),
                    ),
                ),
                ModelReply(text="没有查到"),
            ]

        async def generate(self, *, model, messages, tools=None):
            return self.replies.pop(0)

        async def stream(self, *, model, messages, tools=None):
            yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))

    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: Scripted())
    response = client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "查一下"})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# 引用标注
# ---------------------------------------------------------------------------


def test_search_returns_citations(client):
    base = _create_base(client)
    _add_doc(client, base["id"])

    hits = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "预算超支"}).json()["hits"]

    assert hits
    assert hits[0]["citation"] == "[1]"
    # 编号连续且从 1 开始
    assert [hit["citation"] for hit in hits] == [f"[{i + 1}]" for i in range(len(hits))]


def test_search_citations_follow_ranking(client):
    base = _create_base(client)
    _add_doc(client, base["id"], content="预算管理。" * 20)
    _add_doc(client, base["id"], name="另一个", content="服务器部署在杭州机房。" * 20)

    hits = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "预算超支"}).json()["hits"]

    assert hits[0]["citation"] == "[1]"
    assert "预算" in hits[0]["text"]


# ---------------------------------------------------------------------------
# 读取门
# ---------------------------------------------------------------------------


def test_gate_allows_listed_agent(client, agent, monkeypatch):
    base = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "受限库", "allowed_agent_ids": [agent["id"]]},
    ).json()
    assert base["allowed_agent_ids"] == [agent["id"]]
    assert _tool_can_search(client, agent, base["id"], monkeypatch) is True


def test_gate_blocks_other_agent(client, agent, monkeypatch):
    other = client.post("/api/v1/agents", json={"name": "别的 Agent"}).json()
    base = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "受限库", "allowed_agent_ids": [other["id"]]},
    ).json()

    assert _tool_can_search(client, agent, base["id"], monkeypatch) is False


def test_empty_gate_allows_everyone(client, agent, monkeypatch):
    base = _create_base(client)
    assert base["allowed_agent_ids"] == []
    assert _tool_can_search(client, agent, base["id"], monkeypatch) is True


def test_patch_gate(client, agent):
    base = _create_base(client)
    patched = client.patch(
        f"/api/v1/knowledge-bases/{base['id']}", json={"allowed_agent_ids": [agent["id"]]}
    ).json()
    assert patched["allowed_agent_ids"] == [agent["id"]]

    cleared = client.patch(f"/api/v1/knowledge-bases/{base['id']}", json={"allowed_agent_ids": []}).json()
    assert cleared["allowed_agent_ids"] == []


def _tool_can_search(client, agent, base_id: str, monkeypatch) -> bool:
    """跑一次工具调用，返回模型是否拿到了知识库内容。"""
    client.post(
        "/api/v1/tools",
        json={
            "name": "knowledge_search",
            "description": "检索知识库",
            "input_schema": {
                "type": "object",
                "properties": {
                    "knowledge_base_id": {"type": "string"},
                    "query": {"type": "string"},
                },
                "required": ["knowledge_base_id", "query"],
                "additionalProperties": False,
            },
        },
    )
    client.post(
        "/api/v1/policy-rules",
        json={"agent_id": agent["id"], "tool_name": "knowledge_search", "effect": "allow"},
    )
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={}).json()

    class Scripted(ModelProvider):
        def __init__(self):
            self.replies = [
                ModelReply(
                    text="",
                    tool_calls=(
                        ToolCall(
                            id="call_1",
                            name="knowledge_search",
                            arguments={"knowledge_base_id": base_id, "query": "预算"},
                        ),
                    ),
                ),
                ModelReply(text="好了"),
            ]
            self.calls = []

        async def generate(self, *, model, messages, tools=None):
            self.calls.append(list(messages))
            return self.replies.pop(0)

        async def stream(self, *, model, messages, tools=None):
            yield StreamDone(reply=await self.generate(model=model, messages=messages, tools=tools))

    provider = Scripted()
    monkeypatch.setattr(agent_runtime_module, "get_model_provider", lambda: provider)
    client.post(f"/api/v1/conversations/{conversation['id']}/messages", json={"content": "查一下"})

    tool_message = provider.calls[-1][-1]["content"]
    return "hits" in tool_message and "citation" in tool_message


# ---------------------------------------------------------------------------
# 工具自动注册与默认放行：不再要求管理员手工注册 + 手写 allow 规则
# ---------------------------------------------------------------------------


def test_knowledge_search_works_once_the_tenant_has_a_base(client, agent):
    base = _create_base(client)
    _add_doc(client, base["id"])

    # 没有手工注册、没有 allow 规则：有库就该查得到
    body = client.post(
        f"/api/v1/agents/{agent['id']}/tools/knowledge_search/invoke",
        json={"arguments": {"knowledge_base_id": base["id"], "query": "预算"}},
    ).json()

    assert body["status"] == "succeeded", body
    assert body["result"]["count"] >= 1


def test_knowledge_tool_registration_is_idempotent(client):
    _create_base(client)

    with SessionLocal() as db:
        ensure_knowledge_tool(db)
        db.commit()
        ensure_knowledge_tool(db)
        db.commit()
        count = db.scalar(
            select(func.count()).select_from(ToolDefinition).where(ToolDefinition.name == KNOWLEDGE_TOOL_NAME)
        )

    assert count == 1
