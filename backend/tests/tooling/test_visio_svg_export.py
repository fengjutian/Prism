from unittest.mock import Mock

import pytest
from defusedxml.ElementTree import fromstring

from app.services.tooling.office.pro import native_visio, pro_local


def test_svg_export_prefers_native_page_and_falls_back_when_unavailable(monkeypatch):
    body = b"native"
    args = {"path": "flow.vsdx", "page": 2}
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: body)
    monkeypatch.setattr(native_visio, "is_native", lambda data: data == body)
    export = Mock(return_value=("svg", b"native-svg"))
    portable = Mock(return_value=("svg", b"portable-svg"))
    monkeypatch.setattr(native_visio, "export_svg", export)
    monkeypatch.setattr(pro_local.pro_graph, "visio", portable)
    assert pro_local.process("visio", "export_svg", args, "grant") == ("svg", b"native-svg")
    export.assert_called_once_with(body, 2)
    portable.assert_not_called()
    export.side_effect = native_visio.VisioUnavailable()
    assert pro_local.process("visio", "export_svg", args, "grant") == ("svg", b"portable-svg")
    portable.assert_called_once_with("export_svg", args, [body])


@pytest.mark.skipif(not native_visio.available(), reason="Microsoft Visio is not available")
def test_native_svg_uses_visio_page_geometry(monkeypatch):
    flow = {
        "title": "审批",
        "lanes": ["员工", "主管"],
        "nodes": [
            {"id": "start", "text": "开始", "kind": "start", "lane": 1},
            {"id": "end", "text": "完成", "kind": "end", "lane": 2},
        ],
        "edges": [{"from": "start", "to": "end"}],
    }
    _, body = native_visio.create_flow(flow)
    monkeypatch.setattr(pro_local, "read_local_bytes", lambda path, grant_key: body)
    fmt, content = pro_local.process("visio", "export_svg", {"path": "flow.vsdx", "page": 1}, "grant")
    root = fromstring(content)
    assert fmt == "svg"
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    page = pro_local.pro_graph.visio("check_overlap", {}, [body])["page"]
    width, height = map(float, root.attrib["viewBox"].split()[2:])
    assert width / height == pytest.approx(page["width"] / page["height"], rel=0.001)
    assert b"schemas.microsoft.com/visio" in content
