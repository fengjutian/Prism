"""文件上传导入：排队 → 后台解析（txt/md/csv/html/pdf）→ 索引。

上传接口只做确定且快的校验，解析发生在后台 worker 里。所以这些测试
都需要先 `_drain()` 把队列跑空，才能断言「内容可检索」。
"""

import asyncio
from io import BytesIO

import pytest
from docx import Document
from openpyxl import Workbook
from pptx import Presentation

from app.core.config import settings
from app.services.knowledge_base.index_worker import drain_index_jobs
from app.services.knowledge_base.parsing import extract_text

TEXT = "预算管理的第一条原则是先冻结非必要支出。超过五万元的采购需要财务复核。"


def _create_base(client, name: str = "上传测试") -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, base_id: str, filename: str, data: bytes, content_type: str = "text/plain"):
    return client.post(
        f"/api/v1/knowledge-bases/{base_id}/documents/upload",
        files={"file": (filename, data, content_type)},
    )


def _drain() -> None:
    """把索引队列跑空——后台 worker 在测试里由我们手动驱动。"""
    asyncio.run(drain_index_jobs())


# ---------------------------------------------------------------------------
# 解析层
# ---------------------------------------------------------------------------


def test_extract_plain_text():
    assert extract_text("a.txt", TEXT.encode("utf-8")) == TEXT


def test_extract_markdown_keeps_text():
    raw = "# 标题\n\n正文内容".encode()
    assert "正文内容" in extract_text("notes.md", raw)


def test_extract_gbk_text():
    raw = "服务器部署在杭州".encode("gbk")
    assert "杭州" in extract_text("legacy.txt", raw)


def test_extract_html_strips_tags():
    raw = "<html><style>.a{}</style><body><p>机房在<strong>杭州</strong></p></body></html>".encode()
    text = extract_text("page.html", raw)
    assert "杭州" in text
    assert "<p>" not in text
    assert ".a{}" not in text


def test_extract_unsupported_type():
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        extract_text("a.doc", b"whatever")
    assert excinfo.value.status_code == 415


def test_extract_empty_file():
    from app.core.errors import AppError

    with pytest.raises(AppError):
        extract_text("a.txt", b"")


def test_extract_pdf_uses_pypdf(monkeypatch):
    """只验证我们的胶水：把页文本拼起来、空结果报错。"""

    class FakePage:
        def __init__(self, text):
            self._text = text

        def extract_text(self):
            return self._text

    class FakeReader:
        def __init__(self, _data):
            self.pages = [FakePage("第一页内容"), FakePage("第二页内容")]

    import app.services.knowledge_base.parsing as parsing

    monkeypatch.setattr("pypdf.PdfReader", FakeReader)
    text = parsing.extract_text("doc.pdf", b"%PDF-1.4 fake")
    assert "第一页内容" in text
    assert "第二页内容" in text


def test_extract_pdf_without_text_raises(monkeypatch):
    class FakePage:
        def extract_text(self):
            return ""

    class FakeReader:
        def __init__(self, _data):
            self.pages = [FakePage()]

    import app.services.knowledge_base.parsing as parsing
    from app.core.errors import AppError

    monkeypatch.setattr("pypdf.PdfReader", FakeReader)
    with pytest.raises(AppError) as excinfo:
        parsing.extract_text("scan.pdf", b"%PDF-1.4 fake")
    assert "扫描件" in excinfo.value.message


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------


def test_folder_sync_reuses_document_and_removes_only_matching_source_entries(client, monkeypatch):
    from app.services.knowledge_base import index_worker

    base = _create_base(client)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    source = root + "/folder-sync/" + "a" * 64
    other = root + "/folder-sync/" + "b" * 64

    def upload(content, path="manual/readme.txt"):
        return client.post(
            source + "/files",
            data={"relative_path": path, "parent_folder": "Team"},
            files={"file": ("readme.txt", content, "text/plain")},
        )

    assert upload(b"A", "../escape.txt").status_code == 422
    first = upload(b"First handbook")
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "queued"
    doc_id = first.json()["document_id"]
    path = f"{root}/documents/{doc_id}"
    assert client.get(path).json()["folder_path"] == "Team/manual"
    original_entry = client.get(source).json()["items"][0]
    original_digest = original_entry["sync_digest"]
    remove = f"{source}/files/{doc_id}"
    assert client.delete(remove, params={"digest": original_digest}).status_code == 409
    assert upload(b"First handbook").json()["status"] == "unchanged"
    assert client.get(root + "/index-jobs").json()["total"] == 1
    _drain()
    old_chunks = client.get(path + "/chunks").json()["items"]

    updated = upload(b"Second handbook")
    assert updated.json() == {"document_id": doc_id, "status": "queued"}
    assert client.get(path + "/chunks").json()["items"] == old_chunks
    replace = index_worker.replace_document_chunks

    def fail(*_args):
        raise RuntimeError("failed update")

    monkeypatch.setattr(index_worker, "replace_document_chunks", fail)
    _drain()
    assert client.get(path).json()["update_status"] == "failed"
    assert client.get(path + "/chunks").json()["items"] == old_chunks
    monkeypatch.setattr(index_worker, "replace_document_chunks", replace)
    assert upload(b"Second handbook").json()["status"] == "queued"
    _drain()
    assert client.get(path + "/chunks").json()["items"][0]["text"] == "Second handbook"
    digest = client.get(source).json()["items"][0]["sync_digest"]
    assert digest != original_digest
    manual = _upload(client, base["id"], "manual.txt", b"Manual").json()
    assert client.delete(f"{source}/files/{manual['id']}", params={"digest": ""}).status_code == 404
    assert client.delete(f"{other}/files/{doc_id}", params={"digest": digest}).status_code == 404
    assert client.delete(remove, params={"digest": original_digest}).status_code == 409
    assert client.delete(remove, params={"digest": digest}).status_code == 204
    assert client.get(source).json()["total"] == 0
    assert client.get(f"{root}/documents/{manual['id']}").status_code == 200


def test_folder_import_browsing_and_rename_keep_index_and_original(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "knowledge_retain_originals", True)
    base = _create_base(client)
    root = f"/api/v1/knowledge-bases/{base['id']}"
    content = b"Budget handbook."

    def upload(folder):
        response = client.post(
            root + "/documents/upload",
            data={"folder_path": folder},
            files={"file": ("readme.txt", content, "text/plain")},
        )
        return response

    first = upload("Guides/Setup")
    assert first.status_code == 201, first.text
    first = first.json()
    assert first["name"] == "readme.txt" and first["folder_path"] == "Guides/Setup"
    assert upload("guides/Legacy").status_code == 201
    assert upload("").status_code == 201
    assert upload("../outside").status_code == 422
    assert upload("C:\\absolute").status_code == 422
    assert client.get(root + "/folders").json() == [
        {"name": "Guides", "path": "Guides"},
        {"name": "guides", "path": "guides"},
    ]
    assert client.get(root + "/folders", params={"folder": "Guides"}).json() == [
        {"name": "Setup", "path": "Guides/Setup"},
    ]
    assert client.get(root + "/documents", params={"folder": ""}).json()["total"] == 1
    assert client.get(root + "/documents", params={"folder": "Guides"}).json()["total"] == 0
    matches = client.get(root + "/documents", params={"folder": "Guides/Setup"}).json()["items"]
    assert [item["id"] for item in matches] == [first["id"]]
    _drain()

    path = f"{root}/documents/{first['id']}"
    chunks = client.get(path + "/chunks").json()["items"]
    assert chunks
    assert client.patch(path + "/name", json={"name": "folder/file"}).status_code == 422
    renamed = client.patch(path + "/name", json={"name": " Installation Guide "})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["id"] == first["id"]
    assert renamed.json()["name"] == "Installation Guide"
    assert client.get(path + "/chunks").json()["items"] == chunks
    original = client.get(path + "/original")
    assert original.content == content
    assert "readme.txt" in original.headers["content-disposition"]

    for _ in range(2):
        created = client.post(root + "/folders", json={"folder_path": "Guides/Empty"})
        assert created.status_code == 201, created.text
    assert client.get(root + "/folders", params={"folder": "Guides"}).json() == [
        {"name": "Empty", "path": "Guides/Empty"},
        {"name": "Setup", "path": "Guides/Setup"},
    ]
    assert client.get(root + "/documents", params={"folder": "Guides/Empty"}).json()["total"] == 0
    moved = client.patch(path + "/folder", json={"folder_path": "Guides/Empty"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["folder_path"] == "Guides/Empty"
    assert client.get(root + "/documents", params={"folder": "Guides/Setup"}).json()["total"] == 0
    assert client.get(path + "/chunks").json()["items"] == chunks
    assert client.get(path + "/original").content == content
    assert client.patch(path + "/folder", json={"folder_path": "../outside"}).status_code == 422
    assert client.patch(path + "/folder", json={"folder_path": ""}).json()["folder_path"] == ""
    assert len(client.get(root + "/folders", params={"folder": "Guides"}).json()) == 2


def test_upload_returns_pending_and_indexes_in_background(client):
    """上传成功 ≠ 可检索。返回时是 pending，worker 跑完才是 ready。"""
    base = _create_base(client)
    response = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))
    assert response.status_code == 201, response.text

    body = response.json()
    assert body["name"] == "手册.txt"
    # 还没索引：没有块，也还不能算失败
    assert body["index_status"] == "pending"
    assert body["index_error"] == ""
    assert body["chunk_count"] == 0

    documents = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents").json()
    assert documents["total"] == 1

    _drain()

    refreshed = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{body['id']}").json()
    assert refreshed["index_status"] == "ready"
    assert refreshed["chunk_count"] >= 1


def test_uploaded_content_is_searchable(client):
    base = _create_base(client)
    _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))
    _drain()

    hits = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "预算 复核"}).json()
    assert hits["count"] >= 1
    assert "预算" in hits["hits"][0]["text"]


def test_upload_html(client):
    base = _create_base(client)
    raw = "<p>灾备在深圳</p>".encode()
    response = _upload(client, base["id"], "灾备.html", raw, content_type="text/html")
    assert response.status_code == 201, response.text
    _drain()

    hits = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "灾备 深圳"}).json()
    assert hits["count"] >= 1
    assert "深圳" in hits["hits"][0]["text"]


def test_upload_unsupported_type(client):
    """扩展名判断是确定的——当场 415，不用等后台失败一次。"""
    base = _create_base(client)
    response = _upload(client, base["id"], "报告.doc", b"binary")
    assert response.status_code == 415


def test_upload_accepts_legacy_ppt_extension(client):
    base = _create_base(client)
    response = _upload(client, base["id"], "旧版汇报.ppt", b"not-a-real-ppt")
    assert response.status_code == 201, response.text


def test_upload_accepts_legacy_xls_extension(client):
    base = _create_base(client)
    response = _upload(client, base["id"], "旧版表格.xls", b"not-a-real-xls")
    assert response.status_code == 201, response.text


def test_upload_docx_includes_body_and_table(client):
    document = Document()
    document.add_paragraph("采购审批")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "采购预算"
    stream = BytesIO()
    document.save(stream)
    base = _create_base(client)
    response = _upload(client, base["id"], "报告.docx", stream.getvalue())
    assert response.status_code == 201, response.text
    _drain()
    hits = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "采购 预算"}).json()
    assert "采购审批\n采购预算" in hits["hits"][0]["text"]


def test_upload_xlsx_extracts_multiple_sheets(client):
    workbook = Workbook()
    workbook.active.append(["Budget", 12])
    workbook.create_sheet("Review").append(["Approved", True])
    workbook.create_sheet("Empty")
    stream = BytesIO()
    workbook.save(stream)
    assert extract_text("budget.xlsx", stream.getvalue()) == ("# Sheet\nBudget\t12\n\n# Review\nApproved\tTRUE")
    base = _create_base(client)
    response = _upload(client, base["id"], "budget.xlsx", stream.getvalue())
    assert response.status_code == 201, response.text


def test_upload_pptx_extracts_slide_text(client):
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "年度战略"
    slide.shapes.add_textbox(0, 0, 1_000_000, 1_000_000).text = "海外市场优先"
    stream = BytesIO()
    presentation.save(stream)
    base = _create_base(client)

    response = _upload(client, base["id"], "strategy.pptx", stream.getvalue())
    assert response.status_code == 201, response.text
    _drain()
    hits = client.post(f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "海外 市场"}).json()
    assert "年度战略" in hits["hits"][0]["text"]
    assert "海外市场优先" in hits["hits"][0]["text"]


def test_upload_corrupt_office_file(client):
    """文件坏没坏，只有解析才知道——所以失败落在后台任务上，不在上传请求上。"""
    base = _create_base(client)
    response = _upload(client, base["id"], "broken.xlsx", b"binary")
    assert response.status_code == 201, response.text

    _drain()

    document = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents/{response.json()['id']}").json()
    assert document["index_status"] == "failed"
    assert document["index_error"]


def test_upload_too_large(client, monkeypatch):
    base = _create_base(client)
    monkeypatch.setattr(settings, "knowledge_max_upload_bytes", 10)
    response = _upload(client, base["id"], "big.txt", b"x" * 100)
    assert response.status_code == 413


def test_upload_requires_permission(client, make_key):
    base = _create_base(client)
    viewer = make_key("viewer")
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents/upload",
        files={"file": ("a.txt", b"x", "text/plain")},
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert response.status_code == 403


def test_upload_to_missing_base(client):
    response = _upload(client, "missing", "a.txt", b"text")
    assert response.status_code == 404


def test_upload_is_audited(client):
    base = _create_base(client)
    _upload(client, base["id"], "audit.txt", TEXT.encode())
    logs = client.get("/api/v1/audit-logs", params={"action": "knowledge.document.upload"}).json()
    assert logs["total"] == 1


def test_upload_is_tenant_scoped(client, tenant_key):
    base = _create_base(client)
    other = tenant_key("tenant-b")
    response = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/documents/upload",
        files={"file": ("a.txt", b"x", "text/plain")},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 依赖缺失时的降级（不能让整个应用起不来）
# ---------------------------------------------------------------------------


def test_unavailable_router_returns_501():
    """没装 python-multipart 时，上传端点退化为 501，而不是导入期崩溃。"""
    import asyncio

    import pytest

    from app.api.v1.knowledge.knowledge_upload import upload_document_file_unavailable
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        asyncio.run(upload_document_file_unavailable("kb", None))

    assert excinfo.value.status_code == 501
    assert "python-multipart" in excinfo.value.message


def test_app_registers_exactly_one_upload_route():
    """两个路由（真实/降级）只能注册一个，否则同路径会撞车。"""
    from app.main import app

    uploads = [route for route in app.routes if getattr(route, "path", "").endswith("/documents/upload")]
    assert len(uploads) == 1
