"""产物内容检索 + 全文索引。

覆盖五件事：

1. 产物**正文**里的词能搜到（不是只搜路径 / 工具名）；
2. 跨租户搜不到别人的产物；
3. 二进制产物（zip / 图片）不报错，只是跳过；
4. 关闭开关时现有搜索行为**逐字节不变**；
5. 子串匹配与 FTS5 的召回差异钉住（两者刻意并存，不互相替换）。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import KnowledgeBase, KnowledgeDocument
from app.services.artifacts import index as artifact_index
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.knowledge_base.knowledge import list_visible_bases


@pytest.fixture
def db_session(client):
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            yield db
    finally:
        reset_tenant(token)


def _persist(
    db,
    workspace: Path,
    relative_path: str,
    data: bytes,
    *,
    tool_name: str = "report_generator",
):
    """走真实的落盘路径登记一个产物。

    内容索引是在这条路径上建的（`ArtifactStore.persist` → `artifact_index`），
    所以测试走的就是线上那条路，而不是手工塞索引。
    """
    source = workspace / relative_path
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(data)
    rows = ArtifactStore(db).persist(
        invocation_id="inv-artifact-search",
        run_id="run-artifact-search",
        tool_name=tool_name,
        artifacts=[
            CollectedArtifact(
                relative_path=relative_path,
                source=source,
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        ],
    )
    # 提交后再发请求：留着未提交的事务会把 SQLite 锁住。
    db.commit()
    return rows[0]


def _artifact_hits(payload: list[dict]) -> list[dict]:
    return [hit for hit in payload if hit["kind"] == "artifact"]


# ---------------------------------------------------------------------------
# 1. 正文能搜到
# ---------------------------------------------------------------------------


def test_artifact_content_is_searchable(client, db_session, tmp_path):
    """产物正文里的词要能搜到——路径和工具名里都没有这个词。"""
    artifact = _persist(
        db_session,
        tmp_path,
        "exports/summary.txt",
        "本季度营收创历史新高，采购上限十万元。".encode("utf-8"),
    )
    assert "采购上限" not in artifact.path
    assert "采购上限" not in artifact.tool_name

    hits = client.get("/api/v1/search", params={"q": "采购上限"}).json()
    assert [hit["id"] for hit in _artifact_hits(hits)] == [artifact.id]
    assert "采购上限" in _artifact_hits(hits)[0]["excerpt"]


def test_json_artifact_content_is_searchable(client, db_session, tmp_path):
    """LLM 的结构化输出最常见的落盘格式是 .json，它也要能搜到。"""
    artifact = _persist(
        db_session,
        tmp_path,
        "exports/result.json",
        '{"model": "gpt-4o", "note": "采购上限"}'.encode("utf-8"),
    )
    hits = client.get("/api/v1/search", params={"q": "采购上限"}).json()
    assert [hit["id"] for hit in _artifact_hits(hits)] == [artifact.id]


def test_artifact_content_hit_carries_the_artifact_id(client, db_session, tmp_path):
    """命中要指向**产物**本身（前端据此跳到产物页），不是某个内部文档 id。"""
    artifact = _persist(
        db_session, tmp_path, "exports/summary.txt", "内部代号蓝鲸".encode("utf-8")
    )
    hits = client.get("/api/v1/search", params={"q": "蓝鲸"}).json()
    hit = _artifact_hits(hits)[0]
    assert hit["id"] == artifact.id
    assert hit["title"] == "exports/summary.txt"
    assert "蓝鲸" in hit["excerpt"]


# ---------------------------------------------------------------------------
# 2. 跨租户隔离
# ---------------------------------------------------------------------------


def test_artifact_content_search_is_tenant_scoped(client, db_session, tmp_path, tenant_key):
    """搜不到别人的产物：正文也一样搜不到。"""
    _persist(db_session, tmp_path, "exports/default.txt", "内部代号蓝鲸".encode("utf-8"))

    token = set_tenant("other-tenant")
    try:
        with SessionLocal() as db:
            other = _persist(
                db, tmp_path, "exports/other.txt", "内部代号白鲨".encode("utf-8")
            )
            other_id = other.id
    finally:
        reset_tenant(token)

    # 默认租户搜不到别人的产物
    assert client.get("/api/v1/search", params={"q": "白鲨"}).json() == []
    assert client.get("/api/v1/search", params={"q": "蓝鲸"}).json() != []

    headers = {"Authorization": f"Bearer {tenant_key('other-tenant')}"}
    hits = client.get("/api/v1/search", params={"q": "白鲨"}, headers=headers).json()
    assert [hit["id"] for hit in _artifact_hits(hits)] == [other_id]
    assert client.get("/api/v1/search", params={"q": "蓝鲸"}, headers=headers).json() == []


# ---------------------------------------------------------------------------
# 3. 二进制产物不报错
# ---------------------------------------------------------------------------


def test_binary_artifact_is_skipped_without_error(client, db_session, tmp_path):
    """压缩包没有解析器：跳过，不报错，产物照常登记。"""
    artifact = _persist(
        db_session, tmp_path, "exports/bundle.zip", b"PK\x03\x04" + b"\x00" * 64
    )
    assert artifact.id
    # 搜它不会炸
    assert client.get("/api/v1/search", params={"q": "bundle"}).status_code == 200
    # 也没有为它建文档
    documents = db_session.scalars(select(KnowledgeDocument)).all()
    assert documents == []


def test_image_artifact_is_skipped_without_error(client, db_session, tmp_path):
    """图片没有文本层：跳过（以后可以在这里接 OCR）。"""
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    artifact = _persist(db_session, tmp_path, "exports/chart.png", png)
    assert artifact.id
    assert client.get("/api/v1/search", params={"q": "chart"}).status_code == 200
    assert db_session.scalars(select(KnowledgeDocument)).all() == []


# ---------------------------------------------------------------------------
# 4. 开关关掉 = 老行为
# ---------------------------------------------------------------------------


def test_switch_off_keeps_existing_search_behaviour(
    client, db_session, tmp_path, monkeypatch
):
    """关掉开关后，搜索结果与加索引之前逐字节一致。"""
    artifact = _persist(
        db_session, tmp_path, "exports/summary.txt", "采购上限十万元".encode("utf-8")
    )
    metadata_query = {"q": "summary"}
    content_query = {"q": "采购上限"}

    on_metadata = client.get("/api/v1/search", params=metadata_query).json()
    on_content = client.get("/api/v1/search", params=content_query).json()

    monkeypatch.setattr(artifact_index, "INDEX_ENABLED", False)
    # 真正的开关是 `ARTIFACT_INDEX_ENABLED`（运维可改）；模块常量只是兜底默认值。
    monkeypatch.setattr(settings, "artifact_index_enabled", False)
    off_metadata = client.get("/api/v1/search", params=metadata_query).json()
    off_content = client.get("/api/v1/search", params=content_query).json()

    # 元数据命中逐字节不变
    assert on_metadata == off_metadata
    assert [(hit["kind"], hit["id"], hit["excerpt"]) for hit in off_metadata] == [
        ("artifact", artifact.id, "report_generator")
    ]
    # 老行为里正文搜不到（只搜路径 + 工具名）
    assert off_content == []
    assert on_content != []


def test_switch_off_stops_building_index(client, db_session, tmp_path, monkeypatch):
    """关掉开关后新产物不再建索引（系统库文档数不变）。"""
    _persist(db_session, tmp_path, "exports/first.txt", "采购上限十万元".encode("utf-8"))
    before = len(db_session.scalars(select(KnowledgeDocument)).all())

    monkeypatch.setattr(artifact_index, "INDEX_ENABLED", False)
    # 真正的开关是 `ARTIFACT_INDEX_ENABLED`（运维可改）；模块常量只是兜底默认值。
    monkeypatch.setattr(settings, "artifact_index_enabled", False)
    _persist(db_session, tmp_path, "exports/second.txt", "采购上限十万元".encode("utf-8"))

    assert len(db_session.scalars(select(KnowledgeDocument)).all()) == before


# ---------------------------------------------------------------------------
# 5. 子串召回 vs FTS5 召回
# ---------------------------------------------------------------------------


def test_substring_and_fts_recall_differently(db_session, tmp_path):
    """两条召回刻意并存：各自的强项不一样，测试把它们钉住。"""
    cjk = _persist(
        db_session, tmp_path, "exports/cjk.txt", "采购上限是十万元".encode("utf-8")
    )
    spread = _persist(
        db_session,
        tmp_path,
        "exports/spread.txt",
        "quarterly revenue for the asia region".encode("utf-8"),
    )

    # 中文：子串能命中；FTS5 的分词器把整段中文当成一个 token，命中不了
    assert [
        hit.artifact_id for hit in artifact_index.search_by_substring(db_session, "采购上限")
    ] == [cjk.id]
    assert artifact_index.search_by_fts(db_session, "采购上限") == []

    # 多词不相邻：FTS5 能命中；子串匹配找不到
    assert [
        hit.artifact_id for hit in artifact_index.search_by_fts(db_session, "quarterly asia")
    ] == [spread.id]
    assert artifact_index.search_by_substring(db_session, "quarterly asia") == []


def test_merged_search_uses_both_recall_paths(client, db_session, tmp_path):
    """合并后的检索 = 子串 ∪ FTS5：两种查询都能搜到。"""
    cjk = _persist(
        db_session, tmp_path, "exports/cjk.txt", "采购上限是十万元".encode("utf-8")
    )
    spread = _persist(
        db_session,
        tmp_path,
        "exports/spread.txt",
        "quarterly revenue for the asia region".encode("utf-8"),
    )

    hits = client.get("/api/v1/search", params={"q": "采购上限"}).json()
    assert [hit["id"] for hit in _artifact_hits(hits)] == [cjk.id]

    hits = client.get("/api/v1/search", params={"q": "quarterly asia"}).json()
    assert [hit["id"] for hit in _artifact_hits(hits)] == [spread.id]


# ---------------------------------------------------------------------------
# 索引落点：系统知识库
# ---------------------------------------------------------------------------


def test_system_knowledge_base_holds_artifact_content(db_session, tmp_path):
    """产物正文以知识库文档的身份入库存（切块、向量都复用现成机制）。"""
    artifact = _persist(
        db_session, tmp_path, "exports/summary.txt", "采购上限十万元".encode("utf-8")
    )
    bases = db_session.scalars(
        select(KnowledgeBase).where(KnowledgeBase.is_system.is_(True))
    ).all()
    assert len(bases) == 1
    base = bases[0]

    documents = db_session.scalars(
        select(KnowledgeDocument).where(KnowledgeDocument.knowledge_base_id == base.id)
    ).all()
    assert [document.name for document in documents] == ["exports/summary.txt"]
    assert "采购上限" in documents[0].content
    assert documents[0].chunk_count >= 1
    assert artifact.id


def test_system_knowledge_base_is_hidden_from_the_base_list(db_session, tmp_path):
    """系统库装的是产物，不是用户上传的文档：不出现在用户的知识库列表里。"""
    _persist(db_session, tmp_path, "exports/summary.txt", "采购上限十万元".encode("utf-8"))
    items, total = list_visible_bases(db_session)
    assert total == 0
    assert items == []


def test_each_tenant_gets_its_own_system_base(db_session, tmp_path):
    """系统库是每租户一个，不是全局共用。"""
    _persist(db_session, tmp_path, "exports/default.txt", "采购上限十万元".encode("utf-8"))
    token = set_tenant("other-tenant")
    try:
        with SessionLocal() as db:
            _persist(db, tmp_path, "exports/other.txt", "采购上限十万元".encode("utf-8"))
            other_bases = db.scalars(
                select(KnowledgeBase).where(KnowledgeBase.is_system.is_(True))
            ).all()
            assert len(other_bases) == 1
            assert other_bases[0].tenant_id == "other-tenant"
    finally:
        reset_tenant(token)

    default_bases = db_session.scalars(
        select(KnowledgeBase).where(KnowledgeBase.is_system.is_(True))
    ).all()
    assert len(default_bases) == 1
    assert default_bases[0].tenant_id == "default"
