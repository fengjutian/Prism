"""产物在线预览接口。"""

from __future__ import annotations

import base64
import io
import shutil

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches
from PIL import Image
from prism_tools.engines.advanced import advanced_media
from prism_tools.engines.pro import pro_documents

from app.core.tenancy import reset_tenant, set_tenant
from app.db.session import SessionLocal
from app.models.entities import ToolArtifact
from app.services.storage.registry import get_storage_backend


@pytest.fixture
def db_session(client):
    token = set_tenant("default")
    try:
        with SessionLocal() as db:
            yield db
    finally:
        reset_tenant(token)


_DRAFT = "/api/v1/artifacts/word/render-draft"
_HEADERS = {"Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def test_draft_validation(client):
    assert client.post(_DRAFT, content=b"bad").status_code == 415
    assert client.post(_DRAFT, headers=_HEADERS, content=b"bad").status_code == 422


@pytest.mark.skipif(not shutil.which("soffice") or not advanced_media.pymupdf, reason="No renderer")
def test_render_draft_with_wrapped_crop_and_merged_table(client):
    doc = Document()
    image = Image.new("RGB", (240, 120), "red")
    image.paste((0, 200, 0), (120, 0, 240, 120))
    png = io.BytesIO()
    image.save(png, "PNG")
    p = doc.add_paragraph()
    inline = p.add_run().add_picture(png, width=Inches(1), height=Inches(1))._inline
    fill = inline.xpath(".//pic:blipFill")[0]
    fill.insert(1, parse_xml(f'<a:srcRect {nsdecls("a")} l="50000"/>'))
    anchor = parse_xml(
        f'<wp:anchor {nsdecls("wp")} distT="0" distB="0" distL="0" distR="91440" simplePos="0" '
        'relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        '<wp:positionH relativeFrom="column"><wp:posOffset>0</wp:posOffset></wp:positionH>'
        '<wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV></wp:anchor>'
    )
    for child in list(inline):
        anchor.append(child)
        if child.tag == qn("wp:extent"):
            anchor.append(parse_xml(f'<wp:wrapSquare {nsdecls("wp")} wrapText="bothSides"/>'))
    inline.getparent().replace(inline, anchor)
    p.add_run("Wrapped text continues around the picture. " * 12)
    doc.add_page_break()
    table = doc.add_table(rows=3, cols=3)
    table.style = "Table Grid"
    table.cell(0, 0).merge(table.cell(0, 2)).text = "Header"
    table.cell(1, 0).merge(table.cell(2, 0)).text = "Merged"
    table.cell(2, 2).text = "End"
    stream = io.BytesIO()
    doc.save(stream)
    response = client.post(_DRAFT, headers=_HEADERS, content=stream.getvalue())
    assert response.status_code == 200, response.content[:300]
    assert "no-store" in response.headers["cache-control"]
    with advanced_media.pymupdf.open(stream=response.content, filetype="pdf") as pages:
        assert len(pages) == 2
        first = pages[0]
        words = first.get_text("words")
        assert words[0][0] > min(w[0] for w in words) + 55
        pixels = first.get_pixmap()
        # Image is anchored at the text margin. Both sides must show the retained green half.
        left = int(min(w[0] for w in words))
        for x in (left + 12, left + 60):
            red, green, _ = pixels.pixel(x, int(words[0][1]) + 25)
            assert green > 140 and red < 80
        second = pages[1]
        assert all(second.get_text().count(label) == 1 for label in ("Header", "Merged", "End"))
        assert second.search_for("End")[0].x0 > second.search_for("Merged")[0].x0 + 150


def _docx_bytes() -> bytes:
    """造一个最小的 Word 文档。"""
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("季度报告", level=1)
    document.add_paragraph("这是一段正文。")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _make_artifact(db, filename: str, data: bytes) -> ToolArtifact:
    """登记一个产物，并把文件写进存储后端。"""
    invocation_id = "inv-preview-test"
    key = f"default/{invocation_id}/{filename}"
    get_storage_backend().write_bytes(key, data)
    row = ToolArtifact(
        invocation_id=invocation_id,
        run_id="run-preview-test",
        tool_name="office.exec",
        path=filename,
        size_bytes=len(data),
        sha256="0" * 64,
    )
    db.add(row)
    db.flush()
    # 提交后再发请求：留着未提交的事务会把 SQLite 锁住，
    # 而请求本身也要写库（api_keys.last_used_at）。
    db.commit()
    return row


def test_artifact_read_rule_filters_before_pagination(client, db_session, make_key):
    allowed = _make_artifact(db_session, "abac-visible.txt", b"visible")
    denied = _make_artifact(db_session, "abac-hidden.txt", b"hidden")
    rule = client.post(
        "/api/v1/abac/rules",
        json={
            "name": "Allow one artifact",
            "resource_type": "artifact",
            "action": "read",
            "effect": "allow",
            "match": {"id": allowed.id},
        },
    )
    assert rule.status_code == 201, rule.text
    headers = {"Authorization": f"Bearer {make_key('viewer')}"}
    listing = client.get("/api/v1/artifacts", params={"limit": 1}, headers=headers)
    assert listing.status_code == 200, listing.text
    assert listing.json()["total"] == 1
    assert [item["id"] for item in listing.json()["items"]] == [allowed.id]
    for suffix in ("", "/download", "/preview"):
        assert client.get(f"/api/v1/artifacts/{denied.id}{suffix}", headers=headers).status_code == 403
    search = client.get("/api/v1/search", params={"q": "abac-"}, headers=headers)
    assert search.status_code == 200, search.text
    assert [item["id"] for item in search.json() if item["kind"] == "artifact"] == [allowed.id]


def test_preview_returns_markdown(client, db_session):
    row = _make_artifact(db_session, "report.docx", _docx_bytes())
    response = client.get(f"/api/v1/artifacts/{row.id}/preview")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["artifact_id"] == row.id
    assert body["filename"] == "report.docx"
    assert body["format"] == "docx"
    assert "季度报告" in body["markdown"]


def test_word_revision_download(client, db_session):
    _, revised = pro_documents.word("track_changes", {"old": "季度报告", "new": "年度报告"}, [_docx_bytes()])
    row = _make_artifact(db_session, "tracked.docx", revised)
    response = client.get(f"/api/v1/artifacts/{row.id}/download?preview_revisions=true")
    assert response.status_code == 200, response.text
    assert [r["text"] for r in response.json()["changes"]] == ["季度报告", "年度报告"]
    assert "no-store" in response.headers["Cache-Control"]


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice unavailable")
def test_word_pdf_download(client, db_session):
    row = _make_artifact(db_session, "preview.docx", _docx_bytes())
    response = client.get(f"/api/v1/artifacts/{row.id}/download?preview_pdf=true")
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")


def test_preview_of_unsupported_format_is_422(client, db_session):
    row = _make_artifact(db_session, "notes.txt", "纯文本".encode())
    response = client.get(f"/api/v1/artifacts/{row.id}/preview")
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


def test_preview_of_missing_artifact_is_404(client):
    response = client.get("/api/v1/artifacts/does-not-exist/preview")
    assert response.status_code == 404


def test_preview_of_broken_document_is_422(client, db_session):
    """损坏的文档要报错，不能返回空串——空串会被当成「文档是空的」。"""
    row = _make_artifact(db_session, "broken.docx", b"not a docx at all")
    response = client.get(f"/api/v1/artifacts/{row.id}/preview")
    assert response.status_code == 422, response.text


#: 1×1 透明 PNG。图片预览只做「原样内联」，所以不依赖 Pillow。
_PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def test_content_serves_image_inline(client, db_session):
    """截图类产物要能直接内联显示：真实图片类型 + inline，而不是 octet-stream。"""
    row = _make_artifact(db_session, "screenshots/octop-1.png", _PNG_1PX)
    response = client.get(f"/api/v1/artifacts/{row.id}/content")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"].startswith("inline;")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content == _PNG_1PX


def test_content_rejects_non_image(client, db_session):
    row = _make_artifact(db_session, "notes.txt", "纯文本".encode())
    response = client.get(f"/api/v1/artifacts/{row.id}/content")
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


def test_content_rejects_svg(client, db_session):
    """SVG 能带脚本：内联在平台 origin 下等于开一个 XSS 入口，只能走下载。"""
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    row = _make_artifact(db_session, "chart.svg", svg)
    response = client.get(f"/api/v1/artifacts/{row.id}/content")
    assert response.status_code == 422, response.text


def test_content_of_missing_artifact_is_404(client):
    response = client.get("/api/v1/artifacts/does-not-exist/content")
    assert response.status_code == 404
