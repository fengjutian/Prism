import io
import json
from zipfile import ZipFile

import jsonschema
import pytest
from defusedxml.ElementTree import fromstring
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw
from pptx import Presentation
from pypdf import PdfReader

from app.services.tooling.office import (
    advanced_media,
    local_catalog,
    local_files,
    pro_catalog,
    pro_formats,
    pro_graph,
    pro_local,
    pro_visual,
)


@pytest.fixture(scope="module")
def samples():
    items = {
        "a.txt": b"Alpha",
        "b.txt": b"Bravo",
        "a.html": b"<p>Alpha</p><script>ignore</script>",
        "a.md": b"# Alpha",
        "a.csv": b"label,number\n=1+1,3",
    }
    doc = Document()
    doc.add_paragraph("Alpha")
    doc.add_table(1, 1).cell(0, 0).text = "Alpha"
    deck = Presentation()
    for title in ["Alpha", "Bravo"]:
        deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = title
    book = Workbook()
    for sheet in (book.active, book.create_sheet("Other")):
        sheet.append(["name", "score", "group"])
        sheet.append(["Alpha", 4, "X"])
        sheet.append(["Bravo", 5, "Y"])
    book.active.append(["Alpha", 3, "Y"])
    for ext, obj in [("docx", doc), ("pptx", deck), ("xlsx", book)]:
        buf = io.BytesIO()
        obj.save(buf)
        items["a." + ext] = buf.getvalue()
    pic = Image.new("RGB", (160, 120), "white")
    ImageDraw.Draw(pic).rectangle((10, 10, 100, 100), fill="blue")
    buf = io.BytesIO()
    pic.save(buf, "PNG")
    items["a.png"] = buf.getvalue()
    items["a.vsdx"] = pro_graph.visio("create", {"steps": ["Alpha", "Bravo"]}, [])[1]
    for ext in ["epub", "odt"]:
        items["a." + ext] = pro_formats._package(ext, "Title", "Alpha")[1]
    items["a.zip"] = pro_local._files("snapshot", {}, ["a.txt"], [b"before"])[1]
    fitz = advanced_media.pymupdf
    if fitz:
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((80, 90), "Alpha", fontsize=26)
            widget = fitz.Widget()
            widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            widget.field_name = "Alpha"
            widget.rect = fitz.Rect(100, 100, 250, 130)
            page.add_widget(widget)
            pdf.new_page()
            items["a.pdf"] = pdf.tobytes()
    return items


def _mock_blocks(pic):
    return [{"text": "Alpha", "score": 0.8, "bounds": [10, 10, 110, 45]}]


@pytest.mark.parametrize("name", pro_catalog.TOOLS)
def test_pro(name, samples, monkeypatch):
    def read(path, grant_key):
        assert grant_key == "grant"
        return samples[path]

    monkeypatch.setattr(pro_local, "read_local_bytes", read)
    monkeypatch.setattr(pro_visual, "blocks", _mock_blocks)
    kind, op = name.split(".")
    source = op.split("_")[0] if kind == "convert" else kind
    ext = {
        "word": "docx",
        "excel": "xlsx",
        "ppt": "pptx",
        "image": "png",
        "ocr": "png",
        "visio": "vsdx",
        "text": "txt",
        "markdown": "md",
        "file": "zip",
    }.get(source, source)
    if ext == "pdf" and "a.pdf" not in samples:
        pytest.skip("optional PyMuPDF unavailable")
    path = "a." + ext
    values = {
        "files": ["a.txt", "b.txt"],
        "baseline": "a.zip",
        "paths": [path, path],
        "path": path,
        "threshold": 1,
        "prefix": "item",
        "old": "Alpha",
        "new": "Gamma",
        "page": 1,
        "pages": [2, 1],
        "labels": ["A", "B"],
        "replacements": {"Alpha": "Hello"},
        "x": 12,
        "y": 10,
        "width": 180 if op == "pad" else 30,
        "height": 130 if op == "pad" else 30,
        "text": "Note",
        "records": [{"Alpha": "Hello"}],
        "index": 1,
        "margin": 15,
        "points": 11,
        "family": "Arial",
        "sheet": "Sheet",
        "other": "Other",
        "column": 1,
        "series": 2,
        "metric": 3,
        "cutoff": 2,
        "title": "Example",
        "color": "#ffffff",
        "amounts": [4, 5],
        "steps": ["Alpha", "Bravo"],
        "flow": {
            "lanes": ["员工", "主管", "部门经理", "人事"],
            "nodes": [
                {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
                {"id": "submit", "text": "提交申请", "lane": 1},
                {"id": "review", "text": "主管审批", "lane": 2, "kind": "decision"},
                {"id": "manager", "text": "部门经理审批", "lane": 3, "kind": "decision"},
                {"id": "hr", "text": "人事备案并通知", "lane": 4},
                {"id": "end", "text": "结束", "lane": 4, "kind": "end"},
            ],
            "edges": [
                {"from": "start", "to": "submit"},
                {"from": "submit", "to": "review"},
                {"from": "review", "to": "manager", "label": "超过3天"},
                {"from": "review", "to": "hr", "label": "不超过3天"},
                {"from": "manager", "to": "hr", "label": "通过"},
                {"from": "manager", "to": "submit", "label": "驳回"},
                {"from": "hr", "to": "end"},
            ],
        },
        "source": 2,
        "target": 1,
        "nodes": ["Alpha", "Bravo"],
        "edges": [[1, 2]],
        "tasks": [{"label": "Task", "start": 1, "duration": 5}],
        "confidence": 0.9,
        "radius": 2,
        "tolerance": 12,
    }
    _, keys, ro = local_catalog.TOOLS[name]
    args = {k: values[k] for k in keys.split()}
    props = {k: local_catalog.FIELDS[k] for k in args}
    pro_catalog.constrain(name, props)
    jsonschema.validate(args, local_catalog._object(props))
    result = local_files.process(name, args, "grant")
    if ro:
        assert isinstance(result, dict) and result
        if name == "file.sync_plan":
            assert result == {"added": ["b.txt"], "modified": ["a.txt"], "missing": []}
        if name == "visio.read":
            assert result["total"] == 3
        return
    ext, body = result
    assert body
    stream = io.BytesIO(body)
    if ext == "zip":
        with ZipFile(stream) as z:
            assert z.testzip() is None and z.namelist()
            if name == "file.restore":
                assert z.read("a.txt") == b"before"
    elif ext == "xlsx":
        book = load_workbook(stream)
        if name == "excel.pivot":
            assert list(book.active.values)[1] == ("Alpha", 4, 3)
        if name == "convert.csv_excel":
            assert book.active["A2"].data_type == "s"
    elif ext == "pptx":
        slides = Presentation(stream).slides
        assert slides
        if op == "reorder":
            assert slides[0].shapes.title.text == "Bravo"
    elif ext == "docx":
        doc = Document(stream)
        if op == "comment":
            assert len(doc.comments) == 1
    elif ext == "vsdx":
        assert pro_graph.visio("read", {}, [body])["total"] >= 3
    elif ext == "svg":
        assert fromstring(body).tag.endswith("svg")
    elif ext in ("odt", "epub"):
        assert pro_formats._extract(ext, body) == "Alpha"
    elif ext in ("png", "ico"):
        Image.open(stream).load()
    elif ext == "pdf":
        doc = PdfReader(stream)
        assert doc.pages
        if name == "pdf.redact":
            assert "Alpha" not in doc.pages[0].extract_text()
        if name == "pdf.fill":
            assert doc.get_fields()["Alpha"]["/V"] == "Hello"
    elif ext == "json":
        assert json.loads(body)
    elif name == "convert.html_text":
        assert body == b"Alpha"


def test_visio_flow_includes_lanes_decisions_and_edge_labels():
    flow = {
        "lanes": ["员工", "主管", "部门经理", "人事"],
        "nodes": [
            {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "submit", "text": "提交申请", "lane": 1},
            {"id": "review", "text": "主管审批", "lane": 2, "kind": "decision"},
            {"id": "manager", "text": "部门经理审批", "lane": 3, "kind": "decision"},
            {"id": "hr", "text": "人事备案并通知", "lane": 4},
            {"id": "end", "text": "结束", "lane": 4, "kind": "end"},
        ],
        "edges": [
            {"from": "start", "to": "submit"},
            {"from": "submit", "to": "review"},
            {"from": "review", "to": "manager", "label": "超过3天"},
            {"from": "review", "to": "hr", "label": "不超过3天"},
            {"from": "manager", "to": "submit", "label": "驳回"},
        ],
    }
    _, body = pro_graph.visio("create_flow", {"flow": flow}, [])
    with ZipFile(io.BytesIO(body)) as archive:
        root = fromstring(archive.read("visio/pages/page1.xml"))
    shapes = root.findall("./{*}Shapes/{*}Shape")
    names = [shape.get("NameU") for shape in shapes]
    texts = ["".join("".join(text.itertext()) for text in shape.findall("./{*}Text")) for shape in shapes]
    assert names.count("PrismLane") == 4
    assert "PrismLaneLabel" in names
    assert "PrismEdgeLabel" in names
    assert "主管审批" in texts and "超过3天" in texts
    assert pro_graph.visio("read", {}, [body])["total"] == len(shapes)
    read = pro_graph.visio("flow_read", {}, [body])
    assert read["lanes"] == flow["lanes"]
    assert [node["id"] for node in read["nodes"]] == [node["id"] for node in flow["nodes"]]
    assert read["edges"] == flow["edges"]
    validated = pro_graph.visio("flow_validate", {}, [body])
    assert validated["valid"] is True
    svg = pro_graph.visio("export", {}, [body])[1].decode("utf-8")
    assert "员工" in svg and "主管审批" in svg and "超过3天" in svg
    with pytest.raises(ValueError):
        pro_graph.visio("add_shape", {"title": "额外节点"}, [body])


def test_visio_flow_validate_reports_semantic_issues():
    result = pro_graph._validate_flow(
        {
            "lanes": ["A"],
            "nodes": [
                {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
                {"id": "decision", "text": "判断", "lane": 1, "kind": "decision"},
            ],
            "edges": [{"from": "start", "to": "missing"}],
        }
    )
    assert result["valid"] is False
    assert any("终点不存在" in error for error in result["errors"])
    assert any("没有结束节点" in warning for warning in result["warnings"])


def test_bad_snapshot():
    with pytest.raises(ValueError):
        pro_local._snapshot(pro_local.pack({"a.txt": b"changed", "prism-manifest.json": b"{}"})[1])
    with pytest.raises(ValueError):
        pro_local._files("flatten", {}, ["a/x", "b/x"], [b"a", b"b"])


def test_real_ocr(samples):
    if "a.pdf" not in samples or not isinstance(
        pro_visual.ocr.get_ocr_provider(), pro_visual.ocr.LocalOcrProvider
    ):
        pytest.skip("local OCR unavailable")
    result = pro_visual.pdf("searchable", {"page": 1}, [samples["a.pdf"]])
    with advanced_media.pymupdf.open(stream=result[1], filetype="pdf") as doc:
        assert doc[0].get_text().strip()
