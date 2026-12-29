import io
from zipfile import ZipFile

import pytest
from prism_tools.engines.pro import pro_graph
from pypdf import PdfReader

from app.services.tooling.office.pro import native_visio, pro_local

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


def test_native_visio_layers_and_native_annotations(monkeypatch):
    flow = _flow("原生批注")
    _, body = native_visio.create_flow(flow)
    bodies = {"a.vsdx": body}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: bodies[path])
    _, commented = pro_local.process(
        "visio",
        "add_comment",
        {"path": "a.vsdx", "annotations": [{"target": "node", "id": "start", "text": "批注"}]},
        "grant",
    )
    assert native_visio.is_native(commented)
    bodies["b.vsdx"] = commented
    _, linked = pro_local.process(
        "visio",
        "add_link",
        {
            "path": "b.vsdx",
            "links": [{"target": "node", "id": "start", "url": "https://example.com", "label": "链接"}],
        },
        "grant",
    )
    read = pro_graph.visio("flow_read", {}, [linked])
    assert read["comments"][0]["text"] == "批注"
    assert read["links"][0]["url"] == "https://example.com"
    inspected = pro_graph.visio("inspect", {}, [linked])
    hyperlinks = [
        hyperlink
        for shape in inspected["pages"][0]["shapes"]
        for hyperlink in shape.get("hyperlinks", [])
    ]
    assert any(hyperlink["cells"].get("Address") == "https://example.com" for hyperlink in hyperlinks)
    bodies["c.vsdx"] = linked
    _, layered = pro_local.process(
        "visio", "layer_add", {"path": "c.vsdx", "name": "测试层"}, "grant"
    )
    assert "测试层" in native_visio.list_layers(layered)["pages"][0]["layers"]
    _, assigned = native_visio.assign_layer(
        layered, "测试层", [{"target": "node", "id": "start"}]
    )
    assert "测试层" in native_visio.list_layers(assigned)["pages"][0]["layers"]


def test_native_visio_cross_page_link():
    _, body = native_visio.create_flow_pages([_flow("第一页"), _flow("第二页")])
    _, linked = native_visio.add_page_link(body, 1, "start", 2, "转到第二页")
    inspected = pro_graph.visio("inspect", {}, [linked])
    hyperlinks = [
        hyperlink
        for shape in inspected["pages"][0]["shapes"]
        for hyperlink in shape.get("hyperlinks", [])
    ]
    assert any(hyperlink["cells"].get("SubAddress") for hyperlink in hyperlinks)


def test_native_visio_library():
    stencils = native_visio.list_stencils("BASIC_M")["stencils"]
    assert any(item["name"] == "BASIC_M" for item in stencils)
    masters = native_visio.list_masters("BASIC_M.VSSX")["masters"]
    assert any(item["name_u"] == "Rectangle" for item in masters)
    _, master_body = native_visio.use_master("BASIC_M", "Rectangle")
    assert master_body.startswith(b"PK")
    _, template_body = native_visio.use_template("CFF_VERTICAL_M")
    assert template_body.startswith(b"PK")


def test_native_visio_library_tools():
    stencils = pro_local.process("visio", "stencil_list", {"query": "BASIC_M"}, "grant")
    assert any(item["name"] == "BASIC_M" for item in stencils["stencils"])
    templates = pro_local.process("visio", "template_list", {"query": "CFF_VERTICAL"}, "grant")
    assert templates["templates"]
    masters = pro_local.process("visio", "master_list", {"stencil": "BASIC_M.VSSX"}, "grant")
    assert any(item["name_u"] == "Rectangle" for item in masters["masters"])


def test_native_visio_route_theme_page_and_legend():
    flow = _flow("布局")
    _, body = native_visio.create_flow(flow)
    _, routed = native_visio.set_connector_route(body, "curved")
    with ZipFile(io.BytesIO(routed)) as archive:
        xml = archive.read("visio/pages/page1.xml").decode("utf-8")
    assert "N='ConLineRouteExt' V='2'" in xml
    _, glued = native_visio.glue_connectors(routed)
    _, themed = native_visio.apply_theme(glued, "dark", "Arial", 12)
    contrast = pro_graph.visio("check_contrast", {}, [themed])
    submit = next(item for item in contrast["items"] if item["text"].strip() == "提交申请")
    assert submit["fill"].upper() == "#111827"
    assert submit["text_color"].upper() == "#F9FAFB"
    _, fitted = native_visio.fit_page(themed)
    fitted_page = pro_graph.visio("inspect", {}, [fitted])["pages"][0]
    assert fitted_page["width"] < 12
    _, configured = native_visio.set_page(
        fitted, "A3", "landscape", 12, 0, 0, "页眉", "页脚", "#FFFFFF"
    )
    configured_page = pro_graph.visio("inspect", {}, [configured])["pages"][0]
    assert round(configured_page["width"], 2) == 16.54
    assert round(configured_page["height"], 2) == 11.69
    assert any(shape["name"] == "PrismBackground" for shape in configured_page["shapes"])
    _, titled = native_visio.add_title(configured, 1, "测试标题", 16)
    titled_page = pro_graph.visio("inspect", {}, [titled])["pages"][0]
    assert any(
        shape["name"] == "PrismTitle" and shape["text"].strip() == "测试标题"
        for shape in titled_page["shapes"]
    )
    _, legended = native_visio.add_legend(titled, 1, "all")
    legend_page = pro_graph.visio("inspect", {}, [legended])["pages"][0]
    names = [shape["name"] for shape in legend_page["shapes"]]
    assert "PrismLegendTitle" in names
    assert "PrismLegendSwatch" in names
    assert "PrismLegendText" in names


def test_native_visio_manual_waypoints(monkeypatch):
    flow = _flow("路径点")
    flow["edges"][0]["label"] = "提交"
    flow["edges"][0]["waypoints"] = [{"x": 1.5, "y": 7.2}]
    _, body = native_visio.create_flow(flow)

    def overlay_state(doc):
        page = doc.Pages.Item(1)
        names = [shape.NameU for shape in page.Shapes]
        connector = native_visio._connector_shapes(page)[0]
        return {
            "edges": names.count("PrismWaypointEdge"),
            "labels": names.count("PrismWaypointLabel"),
            "line": connector.CellsU("LinePattern").FormulaU,
        }

    state = native_visio._read_document(body, overlay_state)
    assert state["edges"] == 1
    assert state["labels"] == 1
    assert state["line"] == "0"
    base_flow = _flow("路径点")
    base_flow["edges"][0]["label"] = "提交"
    _, base = native_visio.create_flow(base_flow)
    bodies = {"a.vsdx": base}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: bodies[path])
    _, updated = pro_local.process(
        "visio",
        "connector_waypoints",
        {
            "path": "a.vsdx",
            "waypoints": [
                {"from": "start", "to": "submit", "points": [{"x": 1.5, "y": 7.2}]}
            ],
        },
        "grant",
    )
    read = pro_graph.visio("flow_read", {}, [updated])
    assert read["edges"][0]["waypoints"][0]["x"] == 1.5
    state = native_visio._read_document(updated, overlay_state)
    assert state["edges"] == 1
    assert state["labels"] == 1
    assert state["line"] == "0"
    bodies["b.vsdx"] = updated
    _, removed = pro_local.process(
        "visio",
        "connector_waypoints",
        {
            "path": "b.vsdx",
            "waypoints": [{"from": "start", "to": "submit", "points": []}],
        },
        "grant",
    )
    read = pro_graph.visio("flow_read", {}, [removed])
    assert "waypoints" not in read["edges"][0]
    state = native_visio._read_document(removed, overlay_state)
    assert state["edges"] == 0
    assert state["labels"] == 0
    assert state["line"] != "0"


def test_native_visio_preserves_page_presentation(monkeypatch):
    flow = _flow("保留页面")
    _, source = native_visio.create_flow(flow)
    _, source = native_visio.set_page(
        source, "A3", "landscape", 12, 0, 0, "页眉", "页脚", "#FFFFFF"
    )
    _, source = native_visio.add_title(source, 1, "保留标题", 16)
    _, source = native_visio.add_legend(source, 1, "all")
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: source)
    _, updated = pro_local.process(
        "visio",
        "node_style",
        {"path": "a.vsdx", "node": "submit", "node_style": {"fill": "#FF0000"}},
        "grant",
    )
    page = pro_graph.visio("inspect", {}, [updated])["pages"][0]
    assert round(page["width"], 2) == 16.54
    assert round(page["height"], 2) == 11.69
    names = [shape["name"] for shape in page["shapes"]]
    assert "PrismTitle" in names
    assert "PrismLegendTitle" in names
    assert "PrismBackground" in names
    assert native_visio._read_document(
        updated, lambda doc: (doc.HeaderCenter, doc.FooterCenter)
    ) == ("页眉", "页脚")


def test_native_visio_preserves_theme_route_layers(monkeypatch):
    flow = _flow("保留样式")
    _, source = native_visio.create_flow(flow)
    _, source = native_visio.apply_theme(source, "dark", "Arial", 12)
    _, source = native_visio.set_connector_route(source, "curved")
    _, source = native_visio.add_layer(source, "测试层")
    _, source = native_visio.assign_layer(
        source, "测试层", [{"target": "node", "id": "start"}]
    )
    _, source = native_visio.add_annotations(
        source,
        "links",
        [{"target": "node", "id": "start", "url": "https://example.com", "label": "链接"}],
        flow,
    )
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: source)
    _, updated = pro_local.process(
        "visio",
        "node_style",
        {"path": "a.vsdx", "node": "submit", "node_style": {"fill": "#FF0000"}},
        "grant",
    )

    def read_state(doc):
        page = doc.Pages.Item(1)
        nodes = native_visio._node_shapes(page)
        connectors = native_visio._connector_shapes(page)
        return {
            "layers": [layer.Name for layer in page.Layers],
            "route": connectors[0].CellsU("ConLineRouteExt").FormulaU,
            "start_fill": nodes[0].CellsU("FillForegnd").FormulaU,
            "submit_fill": nodes[1].CellsU("FillForegnd").FormulaU,
            "submit_text": nodes[1].CellsU("Char.Color").FormulaU,
            "links": nodes[0].Hyperlinks.Count,
        }

    state = native_visio._read_document(updated, read_state)
    assert "测试层" in state["layers"]
    assert state["route"] == "2"
    assert "31,41,55" in state["start_fill"]
    assert "255,0,0" in state["submit_fill"]
    assert "249,250,251" in state["submit_text"]
    assert state["links"] == 1


def test_native_visio_page_and_title_tools(monkeypatch):
    flow = _flow("工具")
    _, body = native_visio.create_flow(flow)
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: body)
    _, configured = pro_local.process(
        "visio",
        "set_page",
        {
            "path": "a.vsdx",
            "paper": "A4",
            "orientation": "landscape",
            "page_margin": 10,
            "page_width": 0,
            "page_height": 0,
            "header": "页眉",
            "footer": "页脚",
            "background": "#FFFFFF",
        },
        "grant",
    )
    page = pro_graph.visio("inspect", {}, [configured])["pages"][0]
    assert round(page["width"], 2) == 11.69
    _, titled = pro_local.process(
        "visio",
        "add_title",
        {"path": "a.vsdx", "page": 1, "text": "标题", "points": 16},
        "grant",
    )
    page = pro_graph.visio("inspect", {}, [titled])["pages"][0]
    assert any(shape["name"] == "PrismTitle" for shape in page["shapes"])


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
