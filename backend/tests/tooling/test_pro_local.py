import io
import json
import shutil
from zipfile import ZipFile

import jsonschema
import pytest
from defusedxml.ElementTree import fromstring
from docx import Document
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw
from pptx import Presentation
from prism_tools.engines.pro import pro_formats, pro_graph
from pypdf import PdfReader

from app.services.tooling.office.advanced import advanced_media
from app.services.tooling.office.local import local_catalog, local_files
from app.services.tooling.office.pro import native_visio, pro_catalog, pro_local, pro_visual
from app.services.tooling.office.shared.dependencies import SOFFICE_TOOLS

#: 这些工具要把文档转成 PDF 再渲染，**需要系统里装了 LibreOffice**。
#: CI 的后端 job 不装 LibreOffice（几百 MB），所以按仓库既有惯例
#: （PyMuPDF / 本地 OCR 缺失即跳过）在这里跳过，并写明原因——
#: 不能让「没装 soffice」变成一条红，那会让人误以为工具本身坏了。
#: 名单取自产品代码里的同一份常量（``SOFFICE_TOOLS``），
#: 免得「探测认得、测试不认」：之前这份名单只覆盖了 word.*，
#: 于是 ``convert.office_pdf`` 在 CI 上直接报 FileNotFoundError。

#: 逐工具覆盖样例值（理由见调用处）。
_TOOL_OVERRIDES = {
    "word.reference_style": {"baseline": "a.docx"},
    "word.track_changes": {"old": "Zulu", "new": "Yankee"},
}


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
    # 唯一命中的修订样本：word.track_changes 要求 old 在全文只出现一次，
    # 而 "Alpha" 同时出现在段落和表格单元格里，命中两处会被判歧义。
    doc.add_paragraph("Zulu")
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
    # OCR 块由宿主注入引擎，替换点在这里（_detect 收的是位图字节）。
    monkeypatch.setattr(pro_visual, "_detect", _mock_blocks)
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
    if name in SOFFICE_TOOLS and not shutil.which("soffice"):
        pytest.skip("optional LibreOffice unavailable")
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
        "order": [1, 2],
        "node": "n1",
        "edge": {"from": "n1", "to": "n2"},
        "lane_name": "新泳道",
        "page_name": "新页面",
        "dpi": 144,
        "data": {"owner": "Alice", "priority": 3},
        "alt_items": [{"type": "node", "id": "n1", "alt": "节点说明"}],
        "annotations": [{"target": "node", "id": "n1", "text": "批注"}],
        "links": [{"target": "node", "id": "n1", "url": "https://example.com", "label": "示例"}],
        "node_style": {"fill": "#EEEEEE", "text_color": "#111111", "font_size": 12},
        "edge_style": {"color": "#333333", "dash": "dash", "arrow": "both", "label_position": "above"},
        "position": {"x": 2.0, "y": 3.0},
        "align_axis": "top",
        "axis": "vertical",
        "name": "图层1",
        "targets": [{"target": "node", "id": "n1"}],
        "stencil": "BASIC_M",
        "master": "Rectangle",
        "template": "CFF_VERTICAL_M",
        "to_page": 2,
        "waypoints": [{"from": "n1", "to": "n2", "points": [{"x": 2.0, "y": 3.0}]}],
        "query": "flow",
        "paper": "A4",
        "orientation": "landscape",
        "page_width": 8.27,
        "page_height": 11.69,
        "page_margin": 10,
        "header": "页眉",
        "footer": "页脚",
        "background": "#FFFFFF",
        "route_style": "curved",
        "theme": "blue",
        "legend_mode": "all",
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
        # 报告类工具（word.create_report / word.write_chapter）的新参数。
        "report_type": "technical",
        "chapter_number": 1,
        "chapter_title": "概述",
        "chapter_body": "本章正文。",
        "color": "#ffffff",
        "amounts": [4, 5],
        "steps": ["Alpha", "Bravo"],
        "flow_pages": [
            {
                "title": "主流程",
                "lanes": ["A", "B"],
                "nodes": [
                    {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
                    {"id": "end", "text": "结束", "lane": 2, "kind": "end"},
                ],
                "edges": [{"from": "start", "to": "end"}],
            },
            {
                "title": "异常流程",
                "lanes": ["A", "B"],
                "nodes": [
                    {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
                    {"id": "end", "text": "结束", "lane": 2, "kind": "end"},
                ],
                "edges": [{"from": "start", "to": "end"}],
            },
        ],
        "patch": {
            "nodes_add": [{"id": "n3", "text": "Gamma", "lane": 1}],
            "edges_add": [{"from": "n1", "to": "n3"}],
        },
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
    # 少数工具没法共用同一份样例值：
    # - 参考文档必须是 Word（共享的 baseline 是 ZIP，给 file/Visio 工具用）；
    # - 修订必须命中**唯一**一段正文（样例里的 "Alpha" 同时出现在段落和表格里）。
    args.update(_TOOL_OVERRIDES.get(name, {}))
    props = {k: local_catalog.FIELDS[k] for k in args}
    pro_catalog.constrain(name, props)
    jsonschema.validate(args, local_catalog._object(props))
    if name in {
        "visio.create_native_flow",
        "visio.create_native_flow_pages",
        "visio.import_json",
        "visio.import_csv",
        "visio.import_mermaid",
        "visio.import_bpmn",
        "visio.lane_remove",
        "visio.lane_reorder",
        "visio.page_add",
        "visio.page_delete",
        "visio.page_rename",
        "visio.page_reorder",
        "visio.page_duplicate",
        "visio.export_pdf",
        "visio.export_png",
        "visio.flow_diff",
        "visio.flow_merge",
        "visio.render",
        "visio.add_page_link",
        "visio.layer_list",
        "visio.layer_add",
        "visio.layer_assign",
        "visio.layer_delete",
        "visio.stencil_list",
        "visio.master_list",
        "visio.master_use",
        "visio.template_list",
        "visio.template_use",
        "visio.connector_route",
        "visio.connector_waypoints",
        "visio.connector_glue",
        "visio.page_fit",
        "visio.apply_theme",
        "visio.set_page",
        "visio.add_legend",
        "visio.add_title",
    }:
        pytest.skip("covered by native Visio tests")
    result = local_files.process(name, args, "grant")
    if ro:
        assert isinstance(result, dict) and result
        if name == "file.sync_plan":
            assert result == {"added": ["b.txt"], "modified": ["a.txt"], "missing": []}
        if name == "visio.read":
            assert result["total"] == 3
        return
    ext, body, *metadata = result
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
        "title": "请假审批流程",
        "lanes": ["员工", "主管", "部门经理", "人事"],
        "nodes": [
            {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "submit", "text": "提交申请", "lane": 1},
            {"id": "review", "text": "主管审批", "lane": 2, "kind": "decision", "alt": "主管判断是否超过3天"},
            {"id": "manager", "text": "部门经理审批", "lane": 3, "kind": "decision"},
            {"id": "hr", "text": "人事备案并通知", "lane": 4},
            {"id": "end", "text": "结束", "lane": 4, "kind": "end"},
        ],
        "edges": [
            {"from": "start", "to": "submit"},
            {"from": "submit", "to": "review"},
            {"from": "review", "to": "manager", "label": "超过3天", "alt": "主管判定请假超过3天，转部门经理"},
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
    assert read["title"] == flow["title"]
    assert read["lanes"] == flow["lanes"]
    assert [node["id"] for node in read["nodes"]] == [node["id"] for node in flow["nodes"]]
    assert read["nodes"][2]["alt"] == flow["nodes"][2]["alt"]
    assert read["edges"] == flow["edges"]
    validated = pro_graph.visio("flow_validate", {}, [body])
    assert validated["valid"] is True
    assert pro_graph.visio("check_overlap", {}, [body])["valid"] is True
    assert pro_graph.visio("check_flow", {}, [body])["valid"] is True
    assert pro_graph.visio("check_lanes", {}, [body])["cross_lane_edges"]
    assert pro_graph.visio("check_links", {}, [body])["valid"] is True
    inspected = pro_graph.visio("inspect", {}, [body])
    assert inspected["pages"][0]["shapes"]
    svg = pro_graph.visio("export", {}, [body])[1].decode("utf-8")
    assert "<title>请假审批流程</title>" in svg
    assert "员工" in svg and "主管审批" in svg and "超过3天" in svg
    with pytest.raises(ValueError):
        pro_graph.visio("add_shape", {"title": "额外节点"}, [body])


def test_visio_flow_patch_applies_incremental_changes():
    flow = {
        "lanes": ["A"],
        "nodes": [
            {"id": "n1", "text": "第一步", "lane": 1, "kind": "start"},
            {"id": "n2", "text": "第二步", "lane": 1},
        ],
        "edges": [{"from": "n1", "to": "n2"}],
    }
    updated = pro_graph.patch_flow(
        flow,
        {
            "nodes_update": [{"id": "n1", "text": "新的第一步", "alt": "无障碍说明"}],
            "nodes_add": [{"id": "n3", "text": "第三步", "lane": 1}],
            "edges_add": [{"from": "n2", "to": "n3", "label": "通过"}],
            "edges_remove": [{"from": "n1", "to": "n2"}],
        },
    )
    assert updated["nodes"][0]["text"] == "新的第一步"
    assert updated["nodes"][0]["alt"] == "无障碍说明"
    assert updated["nodes"][-1]["id"] == "n3"
    assert updated["edges"] == [{"from": "n2", "to": "n3", "label": "通过"}]


def test_visio_atomic_flow_edits(monkeypatch):
    flow = {
        "lanes": ["A", "B", "C"],
        "nodes": [
            {"id": "s", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "e", "text": "结束", "lane": 2, "kind": "end"},
        ],
        "edges": [{"from": "s", "to": "e"}],
    }
    _, body = pro_graph.visio("create_flow", {"flow": flow}, [])
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: body)

    def run(op, args):
        ext, result = pro_local.process("visio", op, {"path": "a.vsdx", **args}, "grant")
        assert ext == "vsdx"
        return pro_graph.visio("flow_read", {}, [result])

    assert run("node_rename", {"node": "s", "text": "新的开始"})["nodes"][0]["text"] == "新的开始"
    assert [node["id"] for node in run("node_delete", {"node": "e"})["nodes"]] == ["s"]
    assert run("edge_delete", {"edge": {"from": "s", "to": "e"}})["edges"] == []
    assert run("lane_add", {"lane_name": "D"})["lanes"] == ["A", "B", "C", "D"]
    assert run("lane_remove", {"index": 3})["lanes"] == ["A", "B"]
    assert run("lane_rename", {"index": 2, "lane_name": "主管"})["lanes"] == ["A", "主管", "C"]
    reordered = run("lane_reorder", {"order": [3, 1, 2]})
    assert reordered["lanes"] == ["C", "A", "B"]
    assert [node["lane"] for node in reordered["nodes"]] == [2, 3]


@pytest.mark.parametrize(
    ("op", "filename", "content", "lanes", "node_count"),
    [
        (
            "import_json",
            "a.json",
            '{"lanes":["A","B"],"nodes":[{"id":"s","text":"开始","lane":1,"kind":"start"},'
            '{"id":"e","text":"结束","lane":2,"kind":"end"}],"edges":[{"from":"s","to":"e"}]}',
            ["A", "B"],
            2,
        ),
        (
            "import_csv",
            "a.csv",
            "type,lane,id,text,kind,from,to,label\nnode,A,s,开始,start,,,\nnode,B,e,结束,end,,,\nedge,,,,,s,e,\n",
            ["A", "B"],
            2,
        ),
        (
            "import_mermaid",
            "a.mmd",
            "flowchart TD\nsubgraph A\ns([开始]) --> e([结束])\nend\n",
            ["A"],
            2,
        ),
        (
            "import_bpmn",
            "a.bpmn",
            """<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL">
  <bpmn:process id="p1" name="测试流程">
    <bpmn:laneSet>
      <bpmn:lane id="l1" name="员工">
        <bpmn:flowNodeRef>start</bpmn:flowNodeRef>
        <bpmn:flowNodeRef>task1</bpmn:flowNodeRef>
      </bpmn:lane>
      <bpmn:lane id="l2" name="主管">
        <bpmn:flowNodeRef>end</bpmn:flowNodeRef>
      </bpmn:lane>
    </bpmn:laneSet>
    <bpmn:startEvent id="start" name="开始"/>
    <bpmn:task id="task1" name="提交申请"/>
    <bpmn:endEvent id="end" name="结束"/>
    <bpmn:sequenceFlow id="f1" sourceRef="start" targetRef="task1"/>
    <bpmn:sequenceFlow id="f2" sourceRef="task1" targetRef="end" name="完成"/>
  </bpmn:process>
</bpmn:definitions>""",
            ["员工", "主管"],
            3,
        ),
    ],
)
def test_visio_import_tools(monkeypatch, op, filename, content, lanes, node_count):
    monkeypatch.setattr(native_visio, "available", lambda: False)
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: content.encode("utf-8"))
    ext, body = pro_local.process("visio", op, {"path": filename}, "grant")
    assert ext == "vsdx"
    flow = pro_graph.visio("flow_read", {}, [body])
    assert flow["lanes"] == lanes
    assert len(flow["nodes"]) == node_count


def test_visio_render_falls_back_to_svg(monkeypatch):
    flow = {
        "lanes": ["A"],
        "nodes": [{"id": "n1", "text": "节点", "lane": 1}],
    }
    _, body = pro_graph.visio("create_flow", {"flow": flow}, [])
    monkeypatch.setattr(native_visio, "available", lambda: False)
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: body)
    ext, preview = pro_local.process("visio", "render", {"path": "a.vsdx", "page": 1}, "grant")
    assert ext == "svg"
    assert preview.startswith(b"<?xml") or preview.startswith(b"<svg")


def test_visio_styles_movement_and_layout(monkeypatch):
    flow = {
        "lanes": ["A", "B"],
        "nodes": [
            {"id": "s", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "t", "text": "处理", "lane": 1},
            {"id": "u", "text": "结束", "lane": 1, "kind": "end"},
        ],
        "edges": [{"from": "s", "to": "t"}, {"from": "t", "to": "u"}],
    }
    _, body = pro_graph.visio("create_flow", {"flow": flow}, [])
    bodies = {"a.vsdx": body}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: bodies[path])

    def run(name, args, source="a.vsdx", target="b.vsdx"):
        ext, result = pro_local.process("visio", name, {"path": source, **args}, "grant")
        assert ext == "vsdx"
        bodies[target] = result
        return pro_graph.visio("flow_read", {}, [result])

    styled = run(
        "node_style",
        {
            "node": "s",
            "node_style": {
                "fill": "#EEEEEE",
                "line": "#333333",
                "line_width": 2,
                "text_color": "#111111",
                "font_size": 14,
                "bold": True,
            },
        },
    )
    assert styled["nodes"][0]["style"]["fill"] == "#EEEEEE"
    styled = run(
        "edge_style",
        {
            "edge": {"from": "s", "to": "t"},
            "edge_style": {
                "color": "#FF0000",
                "line_width": 2,
                "dash": "dash",
                "arrow": "both",
                "label_position": "above",
            },
        },
    )
    assert styled["edges"][0]["style"]["dash"] == "dash"
    moved = run("node_move", {"node": "t", "position": {"x": 2.0, "y": 2.0}})
    assert moved["nodes"][1]["x"] == 2.0 and moved["nodes"][1]["y"] == 2.0
    assert all("x" in node and "y" in node for node in moved["nodes"])
    auto = run("auto_layout", {}, source="b.vsdx", target="c.vsdx")
    assert all("x" not in node and "y" not in node for node in auto["nodes"])
    aligned = run("align", {"align_axis": "top"}, target="d.vsdx")
    assert len({round(node["y"], 6) for node in aligned["nodes"]}) == 1
    uneven = run(
        "node_move",
        {"node": "t", "position": {"x": 1.75, "y": 2.0}},
        source="a.vsdx",
        target="e.vsdx",
    )
    assert uneven["nodes"][1]["y"] == 2.0
    distributed = run("distribute", {"axis": "vertical"}, source="e.vsdx", target="f.vsdx")
    ys = sorted((node["y"] for node in distributed["nodes"]), reverse=True)
    assert round(ys[0] - ys[1], 6) == round(ys[1] - ys[2], 6)


def test_visio_accessibility_and_annotations(monkeypatch):
    flow = {
        "lanes": ["A", "B"],
        "nodes": [
            {"id": "s", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "t", "text": "处理", "lane": 2},
        ],
        "edges": [{"from": "s", "to": "t"}],
    }
    _, body = pro_graph.visio("create_flow", {"flow": flow}, [])
    bodies = {"a.vsdx": body}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: bodies[path])
    ext, alt_body = pro_local.process(
        "visio",
        "set_alt_text",
        {
            "path": "a.vsdx",
            "alt_items": [
                {"type": "node", "id": "s", "alt": "开始节点"},
                {"type": "edge", "from": "s", "to": "t", "alt": "提交连线"},
                {"type": "lane", "index": 1, "alt": "员工泳道"},
            ],
        },
        "grant",
    )
    assert ext == "vsdx"
    alt_flow = pro_graph.visio("flow_read", {}, [alt_body])
    assert alt_flow["nodes"][0]["alt"] == "开始节点"
    assert alt_flow["edges"][0]["alt"] == "提交连线"
    assert alt_flow["lane_alt"][0] == "员工泳道"
    assert pro_graph.visio("check_contrast", {}, [alt_body])["valid"] is True
    assert pro_graph.visio("check_reading_order", {}, [alt_body])["valid"] is True
    bodies["b.vsdx"] = alt_body
    ext, commented = pro_local.process(
        "visio",
        "add_comment",
        {"path": "b.vsdx", "annotations": [{"target": "node", "id": "s", "text": "需要确认"}]},
        "grant",
    )
    assert ext == "vsdx"
    bodies["c.vsdx"] = commented
    ext, linked = pro_local.process(
        "visio",
        "add_link",
        {
            "path": "c.vsdx",
            "links": [{"target": "node", "id": "s", "url": "https://example.com", "label": "制度"}],
        },
        "grant",
    )
    assert ext == "vsdx"
    inspected = pro_graph.visio("inspect", {}, [linked])
    assert inspected["comments"][0]["text"] == "需要确认"
    assert inspected["links"][0]["url"] == "https://example.com"
    bodies["d.vsdx"] = linked
    audit = pro_local.process("visio", "audit", {"path": "d.vsdx"}, "grant")
    assert audit["valid"] is True


def test_visio_shape_data_round_trip(monkeypatch):
    flow = {
        "lanes": ["A"],
        "nodes": [{"id": "n1", "text": "节点", "lane": 1}],
    }
    _, body = pro_graph.visio("create_flow", {"flow": flow}, [])
    bodies = {"a.vsdx": body}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: bodies[path])
    ext, updated = pro_local.process(
        "visio",
        "shape_data_set",
        {"path": "a.vsdx", "node": "n1", "data": {"owner": "Alice", "priority": 3}},
        "grant",
    )
    assert ext == "vsdx"
    bodies["b.vsdx"] = updated
    result = pro_local.process("visio", "shape_data_get", {"path": "b.vsdx", "node": "n1"}, "grant")
    assert result["data"] == {"owner": "Alice", "priority": 3}
    assert pro_graph.visio("flow_read", {}, [updated])["nodes"][0]["data"] == {
        "owner": "Alice",
        "priority": 3,
    }


def test_visio_flow_extract_and_merge(monkeypatch):
    first = {
        "lanes": ["A", "B"],
        "nodes": [
            {"id": "s", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "t", "text": "处理", "lane": 2},
        ],
        "edges": [{"from": "s", "to": "t"}],
    }
    second = {
        "lanes": ["B", "C"],
        "nodes": [
            {"id": "u", "text": "处理", "lane": 1},
            {"id": "v", "text": "结束", "lane": 2, "kind": "end"},
        ],
        "edges": [{"from": "u", "to": "v"}],
    }
    _, first_body = pro_graph.visio("create_flow", {"flow": first}, [])
    _, second_body = pro_graph.visio("create_flow", {"flow": second}, [])
    bodies = {"a.vsdx": first_body, "b.vsdx": second_body}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: bodies[path])

    def run(op, args):
        ext, result = pro_local.process("visio", op, {"path": "a.vsdx", **args}, "grant")
        assert ext == "vsdx"
        return pro_graph.visio("flow_read", {}, [result])

    lane = run("flow_extract", {"index": 2})
    assert lane["lanes"] == ["B"]
    assert [node["id"] for node in lane["nodes"]] == ["t"]
    assert lane["nodes"][0]["lane"] == 1
    subflow = run("flow_extract_subflow", {"node": "s"})
    assert [node["id"] for node in subflow["nodes"]] == ["s", "t"]
    assert subflow["edges"] == [{"from": "s", "to": "t"}]
    merged = run("flow_merge", {"baseline": "b.vsdx"})
    assert merged["lanes"] == ["A", "B", "C"]
    assert [node["id"] for node in merged["nodes"]] == ["s", "t", "u", "v"]
    assert merged["edges"] == [{"from": "s", "to": "t"}, {"from": "u", "to": "v"}]


def test_visio_flow_diff(monkeypatch):
    first = {
        "lanes": ["A"],
        "nodes": [
            {"id": "n1", "text": "第一步", "lane": 1, "kind": "start"},
            {"id": "n2", "text": "第二步", "lane": 1},
        ],
        "edges": [{"from": "n1", "to": "n2"}],
    }
    second = {
        "lanes": ["A"],
        "nodes": [
            {"id": "n1", "text": "第一步", "lane": 1, "kind": "start"},
            {"id": "n3", "text": "新步骤", "lane": 1},
        ],
        "edges": [{"from": "n1", "to": "n3"}],
    }
    _, first_body = pro_graph.visio("create_flow", {"flow": first}, [])
    _, second_body = pro_graph.visio("create_flow", {"flow": second}, [])
    bodies = {"a.vsdx": first_body, "b.vsdx": second_body}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: bodies[path])
    result = pro_local.process("visio", "flow_diff", {"path": "a.vsdx", "baseline": "b.vsdx"}, "grant")
    assert result["same"] is False
    assert result["nodes"]["removed"] == ["n2"]
    assert result["nodes"]["added"] == ["n3"]
    assert result["edges"]["removed"] == [{"from": "n1", "to": "n2"}]
    assert result["edges"]["added"] == [{"from": "n1", "to": "n3"}]


def test_native_visio_falls_back_when_unavailable(monkeypatch):
    monkeypatch.setattr(native_visio, "available", lambda: False)
    flow = {
        "lanes": ["A", "B"],
        "nodes": [
            {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "end", "text": "结束", "lane": 2, "kind": "end"},
        ],
        "edges": [{"from": "start", "to": "end"}],
    }
    ext, body = pro_local.process("visio", "create_native_flow", {"flow": flow}, "grant")
    assert ext == "vsdx"
    assert pro_graph.visio("flow_read", {}, [body])["nodes"][0]["id"] == "start"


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
