"""Optional native Visio generation through Microsoft Visio COM automation.

The rest of the Prism Visio engine writes VSDX packages directly and works on
any platform. This module adds a Windows-only path for callers that want real
Visio swimlane containers and dynamic connectors. It is deliberately optional:
callers fall back to the pure-Python generator when Visio is unavailable.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import zipfile
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring

from . import pro_graph


class VisioUnavailable(RuntimeError):
    """Visio COM or its CFF template is not available on this machine."""


_load_win32com = partial(import_module, "win32com.client")
_load_pythoncom = partial(import_module, "pythoncom")
_load_winreg = partial(import_module, "winreg")

_KEEP_PREFIXES = (
    "CFF Container",
    "Swimlane List",
    "Swimlane (vertical)",
    "Swimlane (horizontal)",
    "Phase List",
    "Separator (vertical)",
    "Separator (horizontal)",
)
_TEMPLATE_CACHE: Path | None = None


def available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        _load_win32com()
        winreg = _load_winreg()
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Visio.Application"):
            pass
        return True
    except Exception:
        return False


def is_native(body: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            return "prism/native.flag" in archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def create_flow(flow) -> tuple[str, bytes]:
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise ValueError("；".join(result["errors"]))
    return _create([flow])


def create_flow_pages(pages) -> tuple[str, bytes]:
    if not isinstance(pages, list) or not pages:
        raise ValueError("至少需要一页流程图")
    for page in pages:
        result = pro_graph._validate_flow(page)
        if not result["valid"]:
            raise ValueError("；".join(result["errors"]))
    return _create(pages)


def _template_path(visio) -> Path:
    global _TEMPLATE_CACHE
    if _TEMPLATE_CACHE is not None and _TEMPLATE_CACHE.exists():
        return _TEMPLATE_CACHE
    content = Path(str(visio.Path)) / "Visio Content"
    candidates = sorted(content.glob("*/CFF_VERTICAL_M.VSTX"))
    if not candidates:
        raise VisioUnavailable("未找到 Visio 跨职能流程图模板 CFF_VERTICAL_M.VSTX")
    _TEMPLATE_CACHE = candidates[0]
    return _TEMPLATE_CACHE


def _create(pages) -> tuple[str, bytes]:
    if not available():
        raise VisioUnavailable("未检测到 Microsoft Visio")
    win32com = _load_win32com()
    pythoncom = _load_pythoncom()
    pythoncom.CoInitialize()
    visio = None
    doc = None
    try:
        visio = win32com.DispatchEx("Visio.Application")
        visio.Visible = False
        visio.AlertResponse = 7
        try:
            visio.ScreenUpdating = False
        except Exception:
            pass
        doc = visio.Documents.Add(str(_template_path(visio)))
        base = doc.Pages.Item(1)
        for _ in range(len(pages) - 1):
            base.Duplicate()
        for index, flow in enumerate(pages, 1):
            _prepare_page(doc.Pages.Item(index), flow, doc, index)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "native.vsdx"
            doc.SaveAs(str(path))
            body = path.read_bytes()
        payload: Any = pages[0] if len(pages) == 1 else {"pages": list(pages)}
        return "vsdx", _inject_flow(body, payload)
    except VisioUnavailable:
        raise
    except Exception as exc:
        raise VisioUnavailable(f"Visio 原生生图失败：{exc}") from exc
    finally:
        if doc is not None:
            try:
                doc.Close()
            except Exception:
                pass
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()


def _prepare_page(page, flow, doc, index) -> None:
    title = str(flow.get("title") or f"Page-{index}")[:96]
    page.Name = title if index == 1 else f"{title} ({index})"
    for shape in list(page.Shapes):
        if not (shape.NameU or "").startswith(_KEEP_PREFIXES):
            shape.Delete()
    lanes = _adjust_lanes(page, list(flow["lanes"]))
    shapes = _add_nodes_and_edges(page, flow, lanes, doc)
    _add_connectors(page, flow, doc, shapes)


def _adjust_lanes(page, titles) -> list[Any]:
    lanes = sorted(
        [shape for shape in page.Shapes if (shape.NameU or "").startswith(("Swimlane (vertical)", "Swimlane (horizontal)"))],
        key=lambda shape: shape.CellsU("PinX").ResultIU,
    )
    if not lanes:
        raise VisioUnavailable("Visio 模板中没有泳道")
    while len(lanes) > len(titles):
        lanes[-1].Delete()
        lanes.pop()
    while len(lanes) < len(titles):
        lanes.append(lanes[-1].Duplicate())
    for lane, title in zip(lanes, titles, strict=True):
        lane.Text = title
        lane.AlternativeText = f"泳道：{title}"
    return lanes


def _node_positions(flow, lanes, page_height):
    order = {node["id"]: index for index, node in enumerate(flow["nodes"])}
    lane_nodes = {index: [] for index in range(len(lanes))}
    for node in flow["nodes"]:
        lane_nodes[node["lane"] - 1].append(node)
    distances = _node_distances(flow)
    for items in lane_nodes.values():
        items.sort(key=lambda node: (distances.get(node["id"], 10**9), order[node["id"]]))
    positions = {}
    for lane_index, items in lane_nodes.items():
        x = lanes[lane_index].CellsU("PinX").ResultIU
        for row, node in enumerate(items):
            positions[node["id"]] = (x, page_height - 1.3 - row * 1.25)
    return positions


def _node_distances(flow):
    starts = [node["id"] for node in flow["nodes"] if node.get("kind", "task") == "start"]
    distances = {node_id: 0 for node_id in starts}
    frontier = list(starts)
    while frontier:
        node_id = frontier.pop(0)
        for edge in flow.get("edges", []):
            if edge.get("from") != node_id:
                continue
            target = edge.get("to")
            candidate = distances[node_id] + 1
            if target and candidate < distances.get(target, 10**9):
                distances[target] = candidate
                frontier.append(target)
    return distances


def _add_nodes_and_edges(page, flow, lanes, doc) -> dict[str, Any]:
    page_height = page.PageSheet.CellsU("PageHeight").ResultIU
    positions = _node_positions(flow, lanes, page_height)
    shapes = {}
    masters = {
        "start": "Start/End",
        "end": "Start/End",
        "task": "Process",
        "decision": "Decision",
    }
    for node in flow["nodes"]:
        master_name = masters.get(node.get("kind", "task"), "Process")
        shape = page.Drop(doc.Masters.ItemU(master_name), *positions[node["id"]])
        shape.Text = node["text"]
        shape.AlternativeText = node.get("alt") or node["text"]
        shapes[node["id"]] = shape
    return shapes


def _add_connectors(page, flow, doc, shapes) -> None:
    for edge in flow.get("edges", []):
        start = shapes.get(edge["from"])
        end = shapes.get(edge["to"])
        if start is None or end is None:
            raise ValueError(f"连线引用了不存在的节点：{edge['from']} -> {edge['to']}")
        connector = page.Drop(doc.Masters.ItemU("Dynamic connector"), 0, 0)
        connector.CellsU("BeginX").GlueTo(start.CellsU("PinX"))
        connector.CellsU("EndX").GlueTo(end.CellsU("PinX"))
        if edge.get("label"):
            connector.Text = edge["label"]
        connector.AlternativeText = edge.get("alt") or edge.get("label") or f"{edge['from']} 到 {edge['to']}"


def _inject_flow(body: bytes, payload: Any) -> bytes:
    output = io.BytesIO()
    namespace = "http://schemas.openxmlformats.org/package/2006/content-types"
    with zipfile.ZipFile(io.BytesIO(body)) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "[Content_Types].xml":
                root = fromstring(data)
                if not any(child.get("Extension") == "json" for child in root):
                    ET.SubElement(root, f"{{{namespace}}}Default", Extension="json", ContentType="application/json")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            target.writestr(item, data)
        target.writestr("prism/flow.json", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        target.writestr("prism/native.flag", b"1")
    return output.getvalue()
