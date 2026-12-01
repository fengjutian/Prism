"""文件上传导入：解析（txt/md/csv/html/pdf）与错误处理。"""


from io import BytesIO

import pytest
from docx import Document
from openpyxl import Workbook

from app.core.config import settings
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
        extract_text("a.xls", b"whatever")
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


def test_upload_text_file_creates_chunks(client):
    base = _create_base(client)
    response = _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))
    assert response.status_code == 201, response.text

    body = response.json()
    assert body["name"] == "手册.txt"
    assert body["chunk_count"] >= 1

    documents = client.get(f"/api/v1/knowledge-bases/{base['id']}/documents").json()
    assert documents["total"] == 1


def test_uploaded_content_is_searchable(client):
    base = _create_base(client)
    _upload(client, base["id"], "手册.txt", TEXT.encode("utf-8"))

    hits = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "预算 复核"}
    ).json()
    assert hits["count"] >= 1
    assert "预算" in hits["hits"][0]["text"]


def test_upload_html(client):
    base = _create_base(client)
    raw = "<p>灾备在深圳</p>".encode()
    response = _upload(client, base["id"], "灾备.html", raw, content_type="text/html")
    assert response.status_code == 201, response.text

    hits = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "灾备 深圳"}
    ).json()
    assert hits["count"] >= 1
    assert "深圳" in hits["hits"][0]["text"]


def test_upload_unsupported_type(client):
    base = _create_base(client)
    response = _upload(client, base["id"], "报告.xls", b"binary")
    assert response.status_code == 415


def test_upload_docx_includes_body_and_table(client):
    document = Document()
    document.add_paragraph("采购审批")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "采购预算"
    stream = BytesIO()
    document.save(stream)
    base = _create_base(client)
    response = _upload(client, base["id"], "报告.docx", stream.getvalue())
    assert response.status_code == 201, response.text
    hits = client.post(
        f"/api/v1/knowledge-bases/{base['id']}/search", json={"query": "采购 预算"}
    ).json()
    assert "采购审批\n采购预算" in hits["hits"][0]["text"]


def test_upload_xlsx_extracts_multiple_sheets(client):
    workbook = Workbook()
    workbook.active.append(["Budget", 12])
    workbook.create_sheet("Review").append(["Approved", True])
    workbook.create_sheet("Empty")
    stream = BytesIO()
    workbook.save(stream)
    assert extract_text("budget.xlsx", stream.getvalue()) == (
        "# Sheet\nBudget\t12\n\n# Review\nApproved\tTRUE"
    )
    base = _create_base(client)
    response = _upload(client, base["id"], "budget.xlsx", stream.getvalue())
    assert response.status_code == 201, response.text


def test_upload_corrupt_office_file(client):
    base = _create_base(client)
    response = _upload(client, base["id"], "broken.xlsx", b"binary")
    assert response.status_code == 422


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

    from app.api.knowledge_upload import upload_document_file_unavailable
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        asyncio.run(upload_document_file_unavailable("kb", None))

    assert excinfo.value.status_code == 501
    assert "python-multipart" in excinfo.value.message


def test_app_registers_exactly_one_upload_route():
    """两个路由（真实/降级）只能注册一个，否则同路径会撞车。"""
    from app.main import app

    uploads = [
        route
        for route in app.routes
        if getattr(route, "path", "").endswith("/documents/upload")
    ]
    assert len(uploads) == 1
