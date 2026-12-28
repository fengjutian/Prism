import io
from zipfile import ZipFile

import pytest
from pypdf import PdfReader

from app.services.tooling.office import native_visio, pro_graph, pro_local

pytestmark = pytest.mark.skipif(not native_visio.available(), reason="Microsoft Visio is not available")


def _flow(title: str) -> dict:
    return {
        "title": title,
        "lanes": ["员工", "主管", "部门经理", "人事"],
        "nodes": [
            {"id": "start", "text": "开始", "lane": 1, "kind": "start"},
            {"id": "submit", "text": "提交申请", "lane": 1, "alt": "员工提交请假申请"},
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
            {"from": "hr", "to": "end"},
        ],
    }


def test_native_visio_uses_swimlane_container_and_dynamic_connectors():
    flow = _flow("请假审批流程")
    _, body = pro_local.process("visio", "create_native_flow", {"flow": flow}, "grant")
    with ZipFile(io.BytesIO(body)) as archive:
        assert "prism/flow.json" in archive.namelist()
        assert "prism/native.flag" in archive.namelist()
        page = archive.read("visio/pages/page1.xml").decode("utf-8")
    assert "CFF Container" in page
    assert "Swimlane (vertical)" in page
    assert "Dynamic connector" in page
    assert pro_graph.visio("flow_read", {}, [body])["lanes"] == flow["lanes"]
    assert pro_graph.visio("flow_validate", {}, [body])["valid"] is True
    assert pro_graph.visio("check_overlap", {}, [body])["valid"] is True
    assert pro_graph.visio("check_contrast", {}, [body])["valid"] is True
    assert pro_graph.visio("check_reading_order", {}, [body])["valid"] is True


def test_native_visio_styles_and_positions():
    flow = _flow("样式测试")
    flow["nodes"][1]["style"] = {
        "fill": "#112233",
        "line": "#445566",
        "line_width": 2,
        "text_color": "#FFFFFF",
        "font_size": 14,
        "bold": True,
    }
    flow["edges"][0]["style"] = {
        "color": "#FF0000",
        "line_width": 2,
        "dash": "dash",
        "arrow": "both",
        "label_position": "above",
    }
    flow["nodes"][0]["x"] = 1.0
    flow["nodes"][0]["y"] = 7.0
    _, body = native_visio.create_flow(flow)
    read = pro_graph.visio("flow_read", {}, [body])
    assert read["nodes"][1]["style"]["fill"] == "#112233"
    assert read["edges"][0]["style"]["dash"] == "dash"
    inspected = pro_graph.visio("inspect", {}, [body])
    node_shapes = [shape for shape in inspected["pages"][0]["shapes"] if shape["node"]]
    assert round(node_shapes[0]["pinx"], 2) == 1.0
    assert round(node_shapes[0]["piny"], 2) == 7.0
    contrast = pro_graph.visio("check_contrast", {}, [body])
    submit = next(item for item in contrast["items"] if item["text"].strip() == "提交申请")
    assert submit["fill"].upper() == "#112233"
    assert submit["text_color"].upper() == "#FFFFFF"


def test_native_visio_supports_multiple_pages():
    _, body = native_visio.create_flow_pages([_flow("主流程"), _flow("异常流程")])
    with ZipFile(io.BytesIO(body)) as archive:
        pages = archive.read("visio/pages/pages.xml").decode("utf-8")
    assert pages.count("<Page ") >= 2
    read = pro_graph.visio("flow_read", {}, [body])
    assert len(read["pages"]) == 2
    assert pro_graph.visio("flow_validate", {}, [body])["valid"] is True


def test_native_visio_page_operations():
    _, body = native_visio.create_flow_pages([_flow("第一页"), _flow("第二页")])
    _, added = native_visio.add_page(body, _flow("第三页"))
    read = pro_graph.visio("flow_read", {}, [added])
    assert [page["title"] for page in read["pages"]] == ["第一页", "第二页", "第三页"]
    _, deleted = native_visio.delete_page(added, 2)
    read = pro_graph.visio("flow_read", {}, [deleted])
    assert [page["title"] for page in read["pages"]] == ["第一页", "第三页"]
    _, reordered = native_visio.reorder_pages(deleted, [2, 1])
    read = pro_graph.visio("flow_read", {}, [reordered])
    assert [page["title"] for page in read["pages"]] == ["第三页", "第一页"]
    fmt, pdf = native_visio.export_pdf(reordered, [1, 2])
    assert fmt == "pdf" and pdf.startswith(b"%PDF")
    _, single = native_visio.create_flow(_flow("单页"))
    _, added = native_visio.add_page(single, _flow("追加页"))
    read = pro_graph.visio("flow_read", {}, [added])
    assert [page["title"] for page in read["pages"]] == ["单页", "追加页"]


def test_native_visio_rename_and_duplicate_pages():
    _, body = native_visio.create_flow_pages([_flow("第一页"), _flow("第二页")])
    _, renamed = native_visio.rename_page(body, 1, "主流程")
    read = pro_graph.visio("flow_read", {}, [renamed])
    assert [page["title"] for page in read["pages"]] == ["主流程", "第二页"]
    _, duplicated = native_visio.duplicate_page(renamed, 1)
    read = pro_graph.visio("flow_read", {}, [duplicated])
    assert [page["title"] for page in read["pages"]] == ["主流程", "第二页", "主流程 副本"]
    fmt, pdf = native_visio.export_pdf(duplicated, [1, 2, 3])
    assert fmt == "pdf" and pdf.startswith(b"%PDF")
    fmt, selected = native_visio.export_pdf(duplicated, [2])
    assert fmt == "pdf" and len(PdfReader(io.BytesIO(selected)).pages) == 1


def test_native_visio_exports_pdf_and_png(monkeypatch):
    _, body = native_visio.create_flow(_flow("导出测试"))
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: body)
    fmt, pdf = pro_local.process("visio", "export_pdf", {"path": "a.vsdx", "pages": [1]}, "grant")
    assert fmt == "pdf"
    assert pdf.startswith(b"%PDF")
    fmt, png = native_visio.export_png(body, 1, 144)
    assert fmt == "png"
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    fmt, preview = pro_local.process("visio", "render", {"path": "a.vsdx", "page": 1}, "grant")
    assert fmt == "png"
    assert preview.startswith(b"\x89PNG\r\n\x1a\n")
