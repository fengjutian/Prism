import shutil
from io import BytesIO
from types import SimpleNamespace

import pytest
from docx import Document
from docx.oxml.ns import qn
from PIL import Image
from prism_tools.engines.advanced import advanced_media, advanced_office
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolDefinition
from app.services.agents.catalog import agent_templates
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.local import local_catalog, local_files
from app.services.tooling.office.shared import dependencies
from app.services.tooling.workspace.local_directory import local_directory_grant_key


@pytest.fixture
def sample(tmp_path):
    doc = Document()
    doc.add_heading("Quarterly review", 1)
    p = doc.add_paragraph("Target: ")
    p.add_run("fif").bold = True
    p.add_run("teen units")
    doc.add_page_break()
    doc.add_paragraph("Owner: {{owner}}")
    doc.add_table(1, 1).cell(0, 0).text = "Pending"
    path = tmp_path / "test.docx"
    doc.save(path)
    return path


def run(sample, op, **options):
    return local_files.process("word." + op, {"path": sample.name, **options}, None, sources={sample.name: sample})


def test_continuous_edits_and_inspection(sample):
    assert "owner" in run(sample, "placeholders")["items"]
    assert run(sample, "footnotes")["items"] == run(sample, "bookmarks")["items"] == []
    for old, new in [("fifteen", "twenty"), ("units", "boxes"), ("Target", "Goal")]:
        _, body = run(sample, "track_changes", old=old, new=new)
        sample.write_bytes(body)
    edits = run(sample, "revisions")["items"]
    assert [edit["text"] for edit in edits] == ["Target", "Goal", "fifteen", "twenty", "units", "boxes"]
    assert len({edit["id"] for edit in edits}) == 6
    for old in ("twenty", "Goal: twenty"):
        with pytest.raises(ValueError):
            run(sample, "track_changes", old=old, new="test")


@pytest.mark.skipif(advanced_media.pymupdf is None, reason="PyMuPDF unavailable")
def test_preview_batches_and_empty_pages(sample, monkeypatch):
    with advanced_media.pymupdf.open() as pdf:
        for number in range(1, 8):
            page = pdf.new_page()
            if number != 3:
                page.insert_text((50, 820 if number == 2 else 160), str(number))
        data = pdf.tobytes()
    monkeypatch.setattr(advanced_office, "_office_pdf", lambda *_: ("pdf", data))
    for first, size in ((1, (1440, 2880)), (7, (720, 960))):
        ext, png = run(sample, "preview", page=first)
        assert ext == "png" and Image.open(BytesIO(png)).size == size
    with pytest.raises(ValueError):
        run(sample, "preview", page=8)
    report = run(sample, "layout_check")
    assert report["findings"] == [
        {"page": 2, "issues": ["possible_header_footer_only"]},
        {"page": 3, "issues": ["blank_page"]},
    ]


def test_theme_and_revisions(sample):
    original = sample.read_bytes()
    ext, themed = run(sample, "apply_theme", family="Arial", points=12, theme="blue", margin=22)
    doc = Document(BytesIO(themed))
    assert ext == "docx" and doc.styles["Normal"].font.size.pt == 12
    assert doc.styles["Heading 1"].paragraph_format.keep_with_next
    assert doc.styles["Normal"].element.xpath("./w:rPr/w:rFonts")[0].get(qn("w:eastAsia")) == "Arial"
    assert doc.sections[0].left_margin.mm == pytest.approx(22, abs=0.02)
    _, revised = run(sample, "track_changes", old="fifteen", new="twenty")
    body = Document(BytesIO(revised)).element.body
    assert body.xpath(".//w:del/w:r/w:delText/text()") == ["fif", "teen"]
    assert body.xpath(".//w:ins/w:r/w:t/text()") == ["twenty"]
    assert body.xpath(".//w:ins/w:r/w:rPr/w:b")
    assert len(set(body.xpath(".//w:ins/@w:id | .//w:del/@w:id"))) == 2
    assert body.xpath(".//w:p/w:r/w:t/text()")[1:3] == ["Target: ", " units"]
    _, deleted = run(sample, "track_changes", old="Pending", new="")
    assert Document(BytesIO(deleted)).element.body.xpath(".//w:tc//w:delText/text()") == ["Pending"]
    for old in ("e", "missing"):
        with pytest.raises(ValueError):
            run(sample, "track_changes", old=old, new="test")
    assert sample.read_bytes() == original


@pytest.mark.skipif(
    not shutil.which("soffice") or advanced_media.pymupdf is None, reason="Office rendering unavailable"
)
def test_real_publication(sample):
    ext, data = run(sample, "export_pdf")
    assert ext == "pdf" and data.startswith(b"%PDF")
    report = run(sample, "layout_check")
    assert report["page_count"] == 2
    assert {"page": 2, "issues": ["unfilled_placeholder"]} in report["findings"]
    for page in (1, 2):
        ext, png = run(sample, "render", page=page)
        assert ext == "png" and png.startswith(b"\x89PNG")


def test_missing_renderer(monkeypatch):
    monkeypatch.setattr(dependencies.shutil, "which", lambda _: None)
    tool = SimpleNamespace(name="word.render", execution_type="builtin")
    assert "soffice" in dependencies._dependencies([tool])[tool.name]


def test_registered_word_tools(client):
    writer = next(t for t in agent_templates.default_templates(locale="zh") if t.slug == "document-writer")
    names = {name for name in writer.expert.tools if name.startswith("word.")}
    assert len(names) >= 29
    with SessionLocal() as db:
        local_catalog.register(db)
        rows = {t.name: t for t in db.scalars(select(ToolDefinition).where(ToolDefinition.name.in_(names)))}
        assert rows.keys() == names
        for op, args in {
            "apply_theme": {"theme": "green", "family": "Arial", "points": 11, "margin": 20},
            "track_changes": {"old": "before", "new": ""},
            "export_pdf": {},
            "render": {"page": 1},
            "layout_check": {},
        }.items():
            ToolRegistry.validate_arguments(rows["word." + op], {"artifact_id": "sample", **args})


def test_word_gateway(client, agent, sample, monkeypatch):
    config = sample.parent / "grant.txt"
    config.write_text(str(sample.parent), encoding="utf8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    with SessionLocal() as db:
        local_catalog.register(db)
        item = db.get(Agent, agent["id"])
        item.local_directory_access = "edit"
        item.local_directory_grant_key = local_directory_grant_key(item.id)
        item.directory_guard_enabled = True
        db.commit()
    url = f"/api/v1/agents/{agent['id']}"
    tools = ["word.apply_theme", "word.track_changes"]
    access = client.put(url + "/tool-access", json={"effect": "allow", "tools": tools})
    assert access.status_code == 200, access.text
    args = {"path": sample.name, "theme": "blue", "family": "Arial", "points": 11, "margin": 21}
    for tool in tools:
        response = client.post(f"{url}/tools/{tool}/invoke", json={"arguments": args})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "succeeded", result
        args = {"artifact_id": result["result"]["artifact_id"], "old": "Pending", "new": "Ready"}
