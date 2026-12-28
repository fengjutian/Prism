import io
from zipfile import ZipFile

import pytest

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


def test_native_visio_supports_multiple_pages():
    _, body = native_visio.create_flow_pages([_flow("主流程"), _flow("异常流程")])
    with ZipFile(io.BytesIO(body)) as archive:
        pages = archive.read("visio/pages/pages.xml").decode("utf-8")
    assert pages.count("<Page ") >= 2
    read = pro_graph.visio("flow_read", {}, [body])
    assert len(read["pages"]) == 2
    assert pro_graph.visio("flow_validate", {}, [body])["valid"] is True
