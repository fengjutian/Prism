"""Optional native Visio generation through Microsoft Visio COM automation.

The rest of the Prism Visio engine writes VSDX packages directly and works on
any platform. This module adds a Windows-only path for callers that want real
Visio swimlane containers and dynamic connectors. It is deliberately optional:
callers fall back to the pure-Python generator when Visio is unavailable.
"""

from __future__ import annotations

import copy
import ctypes
import io
import json
import logging
import math
import os
import shutil
import sys
import tempfile
import time
import zipfile
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring
from prism_tools.engines.pro import pro_graph

logger = logging.getLogger(__name__)


class VisioUnavailable(RuntimeError):
    """Visio COM or its CFF template is not available on this machine."""


_load_win32com = partial(import_module, "win32com.client")
_load_winreg = partial(import_module, "winreg")
_load_pymupdf = partial(import_module, "pymupdf")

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


def create_flow(flow, with_waypoints: bool = True) -> tuple[str, bytes]:
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise ValueError("；".join(result["errors"]))
    result = _create([flow])
    if with_waypoints and any(edge.get("waypoints") for edge in flow.get("edges") or []):
        return "vsdx", apply_waypoints(result[1], [flow])
    return result


def create_flow_pages(pages, with_waypoints: bool = True) -> tuple[str, bytes]:
    if not isinstance(pages, list) or not pages:
        raise ValueError("至少需要一页流程图")
    for page in pages:
        result = pro_graph._validate_flow(page)
        if not result["valid"]:
            raise ValueError("；".join(result["errors"]))
    result = _create(pages)
    if with_waypoints and any(
        edge.get("waypoints") for page in pages for edge in (page.get("edges") or [])
    ):
        return "vsdx", apply_waypoints(result[1], pages)
    return result


def export_pdf(body: bytes, pages) -> tuple[str, bytes]:
    if (
        not isinstance(pages, list)
        or not pages
        or not all(isinstance(page, int) and page >= 1 for page in pages)
    ):
        raise ValueError("pages 必须是非空正整数列表")
    if len(set(pages)) != len(pages):
        raise ValueError("pages 不能重复")
    return _export(body, "pdf", pages=pages)


def export_svg(body: bytes, page: int = 1) -> tuple[str, bytes]:
    if not isinstance(page, int) or page < 1:
        raise ValueError("页码必须是正整数")
    return _export(body, "svg", page=page)


def export_png(body: bytes, page: int, dpi: int = 144) -> tuple[str, bytes]:
    if not isinstance(page, int) or page < 1:
        raise ValueError("页码必须是正整数")
    if not isinstance(dpi, int) or not 72 <= dpi <= 600:
        raise ValueError("DPI 必须在 72 到 600 之间")
    return _export(body, "png", page=page, dpi=dpi)


def _export(
    body: bytes,
    fmt: str,
    page: int | None = None,
    pages: list[int] | None = None,
    dpi: int | None = None,
) -> tuple[str, bytes]:
    if not available():
        raise VisioUnavailable("未检测到 Microsoft Visio")
    win32com = _load_win32com()
    folder = Path(tempfile.mkdtemp(prefix="prism-export-"))
    doc = None
    visio = None
    pid = None
    try:
        source = folder / "source.vsdx"
        source.write_bytes(body)
        output = folder / f"output.{fmt}"
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
        visio.Visible = False
        visio.AlertResponse = 7
        try:
            visio.ScreenUpdating = False
        except Exception:
            pass
        doc = visio.Documents.Open(str(source))
        if fmt == "pdf":
            doc.ExportAsFixedFormat(1, str(output), 1, 0)
            binary = output.read_bytes()
            if pages is not None:
                if any(page_number > doc.Pages.Count for page_number in pages):
                    raise ValueError("页码超出范围")
                all_pages = list(range(1, doc.Pages.Count + 1))
                if pages != all_pages:
                    try:
                        pymupdf = _load_pymupdf()
                    except Exception as exc:
                        raise ValueError("PDF 页码筛选需要 PyMuPDF") from exc
                    with pymupdf.open(stream=binary, filetype="pdf") as source_doc, pymupdf.open() as target_doc:
                        for page_number in pages:
                            target_doc.insert_pdf(source_doc, from_page=page_number - 1, to_page=page_number - 1)
                        binary = target_doc.tobytes()
            return fmt, binary
        if page is None or page > doc.Pages.Count:
            raise ValueError("页码超出范围")
        if dpi:
            try:
                visio.Settings.SetRasterExportResolution(3, dpi, dpi, 0)
            except Exception as exc:
                raise ValueError("设置 PNG DPI 失败") from exc
        doc.Pages.Item(page).Export(str(output))
        return fmt, output.read_bytes()
    except (VisioUnavailable, ValueError):
        raise
    except Exception as exc:
        raise VisioUnavailable(f"Visio 导出失败：{exc}") from exc
    finally:
        if doc is not None:
            try:
                doc.Close()
            except Exception:
                pass
            doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        time.sleep(0.2)
        shutil.rmtree(folder, ignore_errors=True)


def add_page(body: bytes, flow) -> tuple[str, bytes]:
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise ValueError("；".join(result["errors"]))
    pages = _flow_pages(body)
    updated = _modify_document(
        body, lambda doc: _add_page(doc, flow, len(pages))
    )
    return "vsdx", _inject_flow(updated, _flow_payload([*pages, flow]))


def delete_page(body: bytes, page: int) -> tuple[str, bytes]:
    if not isinstance(page, int) or page < 1:
        raise ValueError("页码必须是正整数")
    pages = _flow_pages(body)
    if len(pages) <= 1:
        raise ValueError("至少需要保留一页")
    if page > len(pages):
        raise ValueError("页码超出范围")
    updated = _modify_document(body, lambda doc: _delete_page(doc, page, len(pages)))
    remaining = [*pages[: page - 1], *pages[page:]]
    return "vsdx", _inject_flow(updated, _flow_payload(remaining))


def reorder_pages(body: bytes, order) -> tuple[str, bytes]:
    pages = _flow_pages(body)
    if (
        not isinstance(order, list)
        or not all(isinstance(item, int) for item in order)
        or sorted(order) != list(range(1, len(pages) + 1))
    ):
        raise ValueError("order 必须是 1 到当前页数的完整排列")
    updated = _modify_document(body, lambda doc: _reorder_pages(doc, order, len(pages)))
    return "vsdx", _inject_flow(updated, _flow_payload([pages[index - 1] for index in order]))


def rename_page(body: bytes, page: int, name: str) -> tuple[str, bytes]:
    if not isinstance(page, int) or page < 1:
        raise ValueError("页码必须是正整数")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("页名不能为空")
    pages = _flow_pages(body)
    if page > len(pages):
        raise ValueError("页码超出范围")
    updated = _modify_document(body, lambda doc: _rename_page(doc, page, name, len(pages)))
    renamed = [*pages]
    renamed[page - 1] = {**pages[page - 1], "title": name}
    return "vsdx", _inject_flow(updated, _flow_payload(renamed))


def duplicate_page(body: bytes, page: int) -> tuple[str, bytes]:
    if not isinstance(page, int) or page < 1:
        raise ValueError("页码必须是正整数")
    pages = _flow_pages(body)
    if page > len(pages):
        raise ValueError("页码超出范围")
    updated = _modify_document(body, lambda doc: _duplicate_page(doc, page, len(pages)))
    original = pages[page - 1]
    title = original.get("title") or "页面"
    duplicate = {**original, "title": f"{title} 副本"}
    return "vsdx", _inject_flow(updated, _flow_payload([*pages, duplicate]))


def _rename_page(doc, page, name, expected_pages) -> None:
    if doc.Pages.Count != expected_pages:
        raise ValueError("VSDX 页数与结构化 flow 不一致")
    doc.Pages.Item(page).Name = name


def _duplicate_page(doc, page, expected_pages) -> None:
    if doc.Pages.Count != expected_pages:
        raise ValueError("VSDX 页数与结构化 flow 不一致")
    doc.Pages.Item(page).Duplicate()


def _flow_pages(body: bytes) -> list:
    if not is_native(body):
        raise ValueError("页面管理仅支持 Visio 原生多页文件")
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        if "prism/flow.json" not in archive.namelist():
            raise ValueError("缺少结构化 flow")
        payload = json.loads(archive.read("prism/flow.json"))
    if isinstance(payload, dict) and isinstance(payload.get("pages"), list):
        return list(payload["pages"])
    if not isinstance(payload, dict):
        raise ValueError("结构化 flow 格式无效")
    return [payload]


def _flow_payload(pages):
    return pages[0] if len(pages) == 1 else {"pages": list(pages)}


def _add_page(doc, flow, expected_pages) -> None:
    if doc.Pages.Count != expected_pages:
        raise ValueError("VSDX 页数与结构化 flow 不一致")
    page = doc.Pages.Item(1).Duplicate()
    _prepare_page(page, flow, doc, page.Index)


def _delete_page(doc, page, expected_pages) -> None:
    if doc.Pages.Count != expected_pages:
        raise ValueError("VSDX 页数与结构化 flow 不一致")
    doc.Pages.Item(page).Delete(True)


def _reorder_pages(doc, order, expected_pages) -> None:
    if doc.Pages.Count != expected_pages:
        raise ValueError("VSDX 页数与结构化 flow 不一致")
    pages = [doc.Pages.Item(index) for index in range(1, expected_pages + 1)]
    for target, source in enumerate(order, 1):
        pages[source - 1].Index = target


def _modify_document(body: bytes, callback):
    if not available():
        raise VisioUnavailable("未检测到 Microsoft Visio")
    win32com = _load_win32com()
    folder = Path(tempfile.mkdtemp(prefix="prism-page-"))
    doc = None
    visio = None
    pid = None
    try:
        source = folder / "source.vsdx"
        source.write_bytes(body)
        output = folder / "output.vsdx"
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
        visio.Visible = False
        visio.AlertResponse = 7
        try:
            visio.ScreenUpdating = False
        except Exception:
            pass
        doc = visio.Documents.Open(str(source))
        callback(doc)
        doc.SaveAs(str(output))
        doc.Saved = True
        return output.read_bytes()
    except (VisioUnavailable, ValueError):
        raise
    except Exception as exc:
        raise VisioUnavailable(f"Visio 页面操作失败：{exc}") from exc
    finally:
        if doc is not None:
            try:
                doc.Close()
            except Exception:
                pass
            doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        time.sleep(0.2)
        shutil.rmtree(folder, ignore_errors=True)


def _process_id(visio):
    if sys.platform != "win32":
        return None
    try:
        hwnd = int(visio.WindowHandle32)
        if not hwnd:
            return None
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
        return pid.value or None
    except Exception:
        return None


def _wait_for_process(pid, timeout_ms=5000) -> None:
    if not pid or sys.platform != "win32":
        return
    # windll 只在 Windows 上存在；CI 的 mypy 平台钉成 linux，typeshed 里没有这个符号，
    # 所以就地收窄一次（同 local_directory.py 的 WinDLL 处理）。
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(0x00100000 | 0x0001, False, pid)
    if not handle:
        return
    try:
        if kernel32.WaitForSingleObject(handle, timeout_ms) == 0x102:
            kernel32.TerminateProcess(handle, 0)
    finally:
        kernel32.CloseHandle(handle)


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
    visio = None
    doc = None
    folder = None
    pid = None
    try:
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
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
        base = None
        for index, flow in enumerate(pages, 1):
            _prepare_page(doc.Pages.Item(index), flow, doc, index)
        folder = Path(tempfile.mkdtemp(prefix="prism-visio-"))
        path = folder / "native.vsdx"
        doc.SaveAs(str(path))
        doc.Saved = True
        binary = path.read_bytes()
        payload: Any = pages[0] if len(pages) == 1 else {"pages": list(pages)}
        return "vsdx", _inject_flow(binary, payload)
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
            doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        if folder is not None:
            time.sleep(0.2)
            shutil.rmtree(folder, ignore_errors=True)


def _prepare_page(page, flow, doc, index) -> None:
    title = str(flow.get("title") or f"Page-{index}")[:96]
    page.Name = title if index == 1 else f"{title} ({index})"
    for shape in list(page.Shapes):
        if not (shape.NameU or "").startswith(_KEEP_PREFIXES):
            shape.Delete()
    lanes = _adjust_lanes(page, list(flow["lanes"]))
    for shape in page.Shapes:
        if shape.NameU.startswith("CFF Container") and flow.get("title"):
            shape.Text = title
        if shape.NameU.startswith(("CFF Container", "Swimlane (")):
            for part in shape.Shapes:
                if part.CellsU("Height").ResultIU < 1:
                    _flat_fill(part, "#E6EFF8")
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
    return lanes


def _flow_rows(flow):
    """Align handoffs across lanes, reserving a new row for each vertical step."""
    distances = _node_distances(flow)
    incoming = {}
    outgoing = {}
    for edge in flow.get("edges", []):
        incoming.setdefault(edge["to"], []).append(edge["from"])
        outgoing.setdefault(edge["from"], []).append(edge["to"])
    rows = {}
    next_row = {}
    for node in sorted(flow["nodes"], key=lambda item: distances.get(item["id"], 10**9)):
        key, lane = node["id"], node["lane"]
        parents = [rows[parent] for parent in incoming.get(key, []) if parent in rows]
        row = max(next_row.get(lane, 0), max(parents, default=0))
        if len(parents) > 1:
            row = max(row, max(parents) + 1)
        rows[key] = row
        next_row[lane] = row + 1
    # A correction step can be reached before its last reviewer in breadth-first order.
    for node in flow["nodes"]:
        key = node["id"]
        targets = outgoing.get(key, [])
        if targets and all(rows[target] < rows[key] for target in targets) and key in incoming:
            lane = node["lane"]
            # Leave a channel below parallel handoffs for the return path.
            row = max(rows[key], max(rows[parent] for parent in incoming[key]) + 2)
            if row > rows[key]:
                rows[key] = max(row, next_row[lane])
                next_row[lane] = rows[key] + 1
    return rows


def _lane_body_top(lane):
    top = lane.CellsU("PinY").ResultIU + lane.CellsU("Height").ResultIU - lane.CellsU("LocPinY").ResultIU
    heights = [part.CellsU("Height").ResultIU for part in lane.Shapes]
    return top - (min(heights) if len(heights) > 1 else 0.4)


def _node_positions(flow, lanes):
    rows = _flow_rows(flow)
    centers = [lane.CellsU("PinX").ResultIU for lane in lanes]
    top = min(_lane_body_top(lane) for lane in lanes)
    positions = {}
    for node in flow["nodes"]:
        positions[node["id"]] = (centers[node["lane"] - 1], top - 0.55 - rows[node["id"]] * 1.12)
        if node.get("x") is not None and node.get("y") is not None:
            positions[node["id"]] = (float(node["x"]), float(node["y"]))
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


def _rgb(color):
    value = color.lstrip("#")
    return f"RGB({int(value[0:2], 16)},{int(value[2:4], 16)},{int(value[4:6], 16)})"


_KIND_FILL = {
    "start": "#DDF5E4",
    "end": "#FBE3E3",
    "task": "#DDEEFF",
    "decision": "#FFF2CC",
}
_THEMES = {
    "default": {
        **_KIND_FILL,
        "line": "#275578",
        "text": "#12304A",
        "edge": "#275578",
    },
    "blue": {
        **_KIND_FILL,
        "line": "#275578",
        "text": "#12304A",
        "edge": "#275578",
    },
    "green": {
        "start": "#DDF5E4",
        "end": "#FBE3E3",
        "task": "#D9F2E3",
        "decision": "#FFF2CC",
        "line": "#2D6A4F",
        "text": "#14452F",
        "edge": "#2D6A4F",
    },
    "warm": {
        "start": "#DDF5E4",
        "end": "#FBE3E3",
        "task": "#FFF2CC",
        "decision": "#FCE4D6",
        "line": "#8A5A00",
        "text": "#4A2E00",
        "edge": "#8A5A00",
    },
    "dark": {
        "start": "#1F2937",
        "end": "#374151",
        "task": "#111827",
        "decision": "#374151",
        "line": "#93C5FD",
        "text": "#F9FAFB",
        "edge": "#93C5FD",
    },
}
_PAPER_SIZES = {
    "A3": (11.6929, 16.5354),
    "A4": (8.2677, 11.6929),
    "A5": (5.8268, 8.2677),
    "Letter": (8.5, 11.0),
    "Legal": (8.5, 14.0),
}
_ROUTE_STYLES = {"orthogonal": 1, "straight": 2, "center": 16}
_NODE_STYLE_CELLS = (
    "FillForegnd",
    "FillPattern",
    "LineColor",
    "LinePattern",
    "LineWeight",
    "Char.Color",
    "Char.Font",
    "Char.Size",
    "Char.Style",
)
_EDGE_STYLE_CELLS = (
    "LineColor",
    "LinePattern",
    "LineWeight",
    "BeginArrow",
    "EndArrow",
    "Char.Color",
    "Char.Font",
    "Char.Size",
    "Char.Style",
    "ConLineRouteExt",
    "ShapeRouteStyle",
)
_VISUAL_SHAPE_PREFIXES = ("PrismBackground", "PrismTitle", "PrismLegend")


def _apply_native_node_style(shape, node) -> None:
    style = node.get("style") or {}
    if style.get("fill"):
        shape.CellsU("FillForegnd").FormulaU = _rgb(style["fill"])
    if style.get("line"):
        shape.CellsU("LineColor").FormulaU = _rgb(style["line"])
    if style.get("line_width") is not None:
        shape.CellsU("LineWeight").FormulaU = f"{float(style['line_width'])} pt"
    if style.get("text_color"):
        shape.CellsU("Char.Color").FormulaU = _rgb(style["text_color"])
    if style.get("font_size") is not None:
        shape.CellsU("Char.Size").FormulaU = f"{float(style['font_size'])} pt"
    if style.get("bold"):
        shape.CellsU("Char.Style").FormulaU = "1"


def _apply_native_edge_style(connector, edge) -> None:
    style = edge.get("style") or {}
    if style.get("color"):
        connector.CellsU("LineColor").FormulaU = _rgb(style["color"])
    if style.get("line_width") is not None:
        connector.CellsU("LineWeight").FormulaU = f"{float(style['line_width'])} pt"
    if style.get("dash"):
        connector.CellsU("LinePattern").FormulaU = str(pro_graph._LINE_PATTERNS.get(style["dash"], 1))
    if style.get("arrow"):
        begin_arrow, end_arrow = pro_graph._arrow_cells(style)
        connector.CellsU("BeginArrow").FormulaU = str(begin_arrow)
        connector.CellsU("EndArrow").FormulaU = str(end_arrow)


def _polyline_midpoint(flat):
    total = 0.0
    segments = []
    for index in range(0, len(flat) - 2, 2):
        x1, y1 = flat[index], flat[index + 1]
        x2, y2 = flat[index + 2], flat[index + 3]
        length = math.hypot(x2 - x1, y2 - y1)
        segments.append((x1, y1, x2, y2, length))
        total += length
    if total <= 0:
        return flat[0], flat[1]
    target = total / 2
    for x1, y1, x2, y2, length in segments:
        if target <= length:
            ratio = target / length if length else 0
            return x1 + (x2 - x1) * ratio, y1 + (y2 - y1) * ratio
        target -= length
    return flat[-2], flat[-1]


def _apply_waypoints(page, connector, edge) -> None:
    points = edge.get("waypoints") or []
    if not points:
        return
    style = {}
    for cell in (
        "LineColor",
        "LineWeight",
        "LinePattern",
        "BeginArrow",
        "EndArrow",
        "Char.Color",
        "Char.Font",
        "Char.Size",
    ):
        try:
            if connector.CellExistsU(cell, 0):
                style[cell] = connector.CellsU(cell).FormulaU
        except Exception:
            pass
    begin_x = connector.CellsU("BeginX").ResultIU
    begin_y = connector.CellsU("BeginY").ResultIU
    end_x = connector.CellsU("EndX").ResultIU
    end_y = connector.CellsU("EndY").ResultIU
    flat = [begin_x, begin_y]
    for point in points:
        flat.extend((float(point["x"]), float(point["y"])))
    flat.extend((end_x, end_y))
    shape = page.DrawPolyline(flat, 0)
    shape.NameU = "PrismWaypointEdge"
    shape.CellsU("FillPattern").FormulaU = "0"
    for cell, formula in style.items():
        if cell in {"BeginArrow", "EndArrow"}:
            continue
        try:
            if shape.CellExistsU(cell, 0):
                shape.CellsU(cell).FormulaU = formula
        except Exception:
            pass
    for cell in ("BeginArrow", "EndArrow"):
        try:
            if shape.CellExistsU(cell, 0) and cell in style:
                shape.CellsU(cell).FormulaU = style[cell]
        except Exception:
            pass
    connector.CellsU("LinePattern").FormulaU = "0"
    connector.CellsU("BeginArrow").FormulaU = "0"
    connector.CellsU("EndArrow").FormulaU = "0"
    connector.Text = ""
    _copy_shape_layers(connector, page, shape)
    label = edge.get("label") or ""
    if label:
        label_x, label_y = _polyline_midpoint(flat)
        label_position = (edge.get("style") or {}).get("label_position", "middle")
        if label_position == "above":
            label_y += 0.2
        elif label_position == "below":
            label_y -= 0.2
        text_shape = _draw_text_box(
            page,
            "PrismWaypointLabel",
            label_x - 0.7,
            label_y - 0.15,
            label_x + 0.7,
            label_y + 0.15,
            label,
            9,
            False,
        )
        for cell in ("Char.Color", "Char.Font", "Char.Size"):
            if cell in style:
                try:
                    text_shape.CellsU(cell).FormulaU = style[cell]
                except Exception:
                    pass
        _copy_shape_layers(connector, page, text_shape)


def _apply_page_waypoints(page, flow) -> None:
    connectors = _connector_shapes(page)
    for index, edge in enumerate(flow.get("edges") or []):
        if index < len(connectors):
            _apply_waypoints(page, connectors[index], edge)


def _flat_fill(shape, color):
    shape.CellsU("FillPattern").FormulaU = "1"
    shape.CellsU("FillForegnd").FormulaU = _rgb(color)
    shape.CellsU("ShdwPattern").FormulaU = "0"


def _fit_swimlanes(page, lanes, positions):
    # Keep the bottom margin fixed. List shapes have top anchors, unlike lanes.
    lane = lanes[0]
    bottom = lane.CellsU("PinY").ResultIU - lane.CellsU("LocPinY").ResultIU
    delta = bottom + 0.6 - min(y for _, y in positions.values())
    frame = []
    for shape in page.Shapes:
        if shape.NameU.startswith(_KEEP_PREFIXES):
            height = shape.CellsU("Height").ResultIU
            frame.append((shape, height, shape.CellsU("PinY").ResultIU - shape.CellsU("LocPinY").ResultIU))
    for shape, height, base in frame:
        shape.CellsU("Height").FormulaForceU = f"{height + delta} in"
        shape.CellsU("PinY").FormulaForceU = f"{base + shape.CellsU('LocPinY').ResultIU} in"
    right = max(item.CellsU("PinX").ResultIU + item.CellsU("Width").ResultIU / 2 for item in lanes)
    sheet = page.PageSheet
    sheet.CellsU("PageWidth").FormulaU = f"{right + 0.4} in"
    sheet.CellsU("PageHeight").FormulaU = f"{sheet.CellsU('PageHeight').ResultIU + delta} in"
    # Visio can re-anchor the whole CFF container at its old top during resize.
    page.CenterDrawing()


def _add_nodes_and_edges(page, flow, lanes, doc) -> dict[str, Any]:
    positions = _node_positions(flow, lanes)
    if positions and not any(node.get("x") is not None for node in flow["nodes"]) and not any(
        edge.get("waypoints") for edge in flow.get("edges", [])
    ):
        _fit_swimlanes(page, lanes, positions)
        positions = _node_positions(flow, lanes)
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
        _flat_fill(shape, _KIND_FILL.get(node.get("kind"), _KIND_FILL["task"]))
        shape.CellsU("LineColor").FormulaU = _rgb("#42668A")
        shape.CellsU("LineWeight").FormulaU = "1 pt"
        shape.CellsU("Char.Color").FormulaU = _rgb("#12304A")
        _apply_native_node_style(shape, node)
        shapes[node["id"]] = shape
    return shapes


def _add_connectors(page, flow, doc, shapes) -> None:
    edges = flow.get("edges", [])
    pairs = {(item["from"], item["to"]) for item in edges}
    automatic = not any(node.get("x") is not None for node in flow["nodes"]) and not any(
        item.get("waypoints") for item in edges
    )
    corrections = {source for source, target in pairs if (target, source) in pairs and
                   shapes[source].CellsU("PinY").ResultIU < shapes[target].CellsU("PinY").ResultIU}
    lanes = {node["id"]: node["lane"] for node in flow["nodes"]}
    sources: dict[str, set[Any]] = {}
    for item in edges:
        sources.setdefault(item["to"], set()).add(lanes.get(item["from"]))
    for edge in flow.get("edges", []):
        start = shapes.get(edge["from"])
        end = shapes.get(edge["to"])
        if start is None or end is None:
            raise ValueError(f"连线引用了不存在的节点：{edge['from']} -> {edge['to']}")
        connector = page.Drop(doc.Masters.ItemU("Dynamic connector"), 0, 0)
        if automatic:
            connector.CellsU("ShapeRouteStyle").FormulaU = "1"
        connector.CellsU("LineWeight").FormulaU = "1 pt"
        connector.CellsU("LineColor").FormulaU = _rgb("#42668A")
        connector.CellsU("Char.Color").FormulaU = _rgb("#12304A")
        source, target = edge["from"], edge["to"]
        begin, finish = connector.CellsU("BeginX"), connector.CellsU("EndX")
        if automatic and lanes[source] != lanes[target] and (target, source) in pairs:
            # Give opposing arrows separate ports, leaving the main vertical path free.
            if start.CellsU("PinY").ResultIU < end.CellsU("PinY").ResultIU:
                begin.GlueToPos(start, 0.5, 1)
                finish.GlueToPos(end, float(lanes[source] > lanes[target]), 0.22)
            else:
                begin.GlueToPos(start, 0.25, 0)
                finish.GlueToPos(end, float(lanes[source] > lanes[target]), 0.75)
            connector.CellsU("LineColor").FormulaU = _rgb("#B45309")
        elif automatic and target in corrections and lanes[source] != lanes[target]:
            begin.GlueToPos(start, 0.5, 0)
            finish.GlueToPos(end, float(lanes[source] > lanes[target]), 0.25)
            connector.CellsU("LineColor").FormulaU = _rgb("#B45309")
        elif automatic and len(sources[target]) > 1 and lanes[source] != lanes[target]:
            nearest = min(sources[target], key=lambda lane: abs(lane - lanes[target]))
            begin.GlueTo(start.CellsU("PinX"))
            if lanes[source] == nearest:
                finish.GlueToPos(end, 0.5, 1)
            else:
                finish.GlueToPos(end, float(lanes[source] > lanes[target]), 0.5)
        else:
            begin.GlueTo(start.CellsU("PinX"))
            finish.GlueTo(end.CellsU("PinX"))
        if edge.get("label"):
            connector.Text = edge["label"]
        _apply_native_edge_style(connector, edge)


def _read_document(body: bytes, callback):
    if not available():
        raise VisioUnavailable("未检测到 Microsoft Visio")
    win32com = _load_win32com()
    folder = Path(tempfile.mkdtemp(prefix="prism-read-"))
    doc = None
    visio = None
    pid = None
    try:
        source = folder / "source.vsdx"
        source.write_bytes(body)
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
        visio.Visible = False
        visio.AlertResponse = 7
        doc = visio.Documents.Open(str(source))
        return callback(doc)
    finally:
        if doc is not None:
            try:
                doc.Close()
            except Exception:
                pass
            doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        time.sleep(0.2)
        shutil.rmtree(folder, ignore_errors=True)


def _master_name(shape) -> str:
    try:
        master = shape.Master
        return master.NameU if master is not None else ""
    except Exception:
        return ""


def _node_shapes(page):
    shapes = []
    for shape in page.Shapes:
        name = shape.NameU or ""
        master = _master_name(shape)
        if name.startswith(("Process", "Decision", "Start/End")) or master in {"Process", "Decision", "Start/End"}:
            shapes.append(shape)
    return shapes


def _connector_shapes(page):
    shapes = []
    for shape in page.Shapes:
        name = shape.NameU or ""
        master = _master_name(shape)
        if name.startswith("Dynamic connector") or master == "Dynamic connector":
            shapes.append(shape)
    return shapes


def _lane_shapes(page):
    shapes = []
    for shape in page.Shapes:
        name = shape.NameU or ""
        master = _master_name(shape)
        if name.startswith("Swimlane") or "Swimlane" in master:
            shapes.append(shape)
    return sorted(shapes, key=lambda shape: shape.CellsU("PinX").ResultIU)


def _target_shape(page, flow, item):
    target = item.get("target")
    if target == "node":
        shapes = _node_shapes(page)
        ids = [node.get("id") for node in flow.get("nodes") or []]
        node_id = item.get("id")
        if node_id not in ids:
            raise ValueError(f"节点不存在：{node_id}")
        index = ids.index(node_id)
        if index >= len(shapes):
            raise ValueError("无法定位节点形状")
        return shapes[index]
    if target == "edge":
        shapes = _connector_shapes(page)
        edges = [(edge.get("from"), edge.get("to")) for edge in flow.get("edges") or []]
        pair = (item.get("from"), item.get("to"))
        if pair not in edges:
            raise ValueError("连线不存在")
        index = edges.index(pair)
        if index >= len(shapes):
            raise ValueError("无法定位连线形状")
        return shapes[index]
    if target == "lane":
        shapes = _lane_shapes(page)
        index = item.get("index")
        if not isinstance(index, int) or not 1 <= index <= len(shapes):
            raise ValueError("泳道序号超出范围")
        return shapes[index - 1]
    raise ValueError("target 必须是 node、edge 或 lane")


def _find_layer(page, name):
    for layer in page.Layers:
        if layer.Name == name:
            return layer
    return None


def add_annotations(body: bytes, field: str, items, payload):
    pages = _flow_pages(body)
    if len(pages) != 1:
        raise ValueError("批注和超链接当前仅支持单页 flow")
    flow = pages[0]

    def action(doc):
        page = doc.Pages.Item(1)
        for item in items:
            if item.get("target") == "page":
                continue
            shape = _target_shape(page, flow, item)
            if field == "comments":
                shape.Comments.Add(item.get("text") or "")
            else:
                hyperlink = shape.AddHyperlink()
                hyperlink.Address = item.get("url") or ""
                hyperlink.SubAddress = item.get("subaddress") or ""
                hyperlink.Description = item.get("label") or item.get("url") or ""

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, payload)


def add_page_link(body: bytes, source_page: int, node_id: str, target_page: int, label: str):
    pages = _flow_pages(body)
    if len(pages) < 2:
        raise ValueError("跨页链接需要多页 VSDX")
    if not isinstance(source_page, int) or not 1 <= source_page <= len(pages):
        raise ValueError("来源页码超出范围")
    if not isinstance(target_page, int) or not 1 <= target_page <= len(pages):
        raise ValueError("目标页码超出范围")
    flow = pages[source_page - 1]
    ids = [node.get("id") for node in flow.get("nodes") or []]
    if node_id not in ids:
        raise ValueError(f"节点不存在：{node_id}")
    index = ids.index(node_id)

    def action(doc):
        shapes = _node_shapes(doc.Pages.Item(source_page))
        if index >= len(shapes):
            raise ValueError("无法定位节点形状")
        hyperlink = shapes[index].AddHyperlink()
        hyperlink.Address = ""
        hyperlink.SubAddress = doc.Pages.Item(target_page).Name
        hyperlink.Description = label or f"转到第 {target_page} 页"

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def list_layers(body: bytes):
    return _read_document(
        body,
        lambda doc: {
            "pages": [
                {"name": page.Name, "layers": [layer.Name for layer in page.Layers]}
                for page in doc.Pages
            ]
        },
    )


def add_layer(body: bytes, name: str):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("图层名不能为空")
    pages = _flow_pages(body)

    def action(doc):
        for page in doc.Pages:
            if _find_layer(page, name) is None:
                page.Layers.Add(name)

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def assign_layer(body: bytes, name: str, targets):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("图层名不能为空")
    pages = _flow_pages(body)
    flow = pages[0]

    def action(doc):
        page = doc.Pages.Item(1)
        layer = _find_layer(page, name)
        if layer is None:
            layer = page.Layers.Add(name)
        for target in targets:
            layer.Add(_target_shape(page, flow, target), 1)

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def delete_layer(body: bytes, name: str):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("图层名不能为空")
    pages = _flow_pages(body)

    def action(doc):
        for page in doc.Pages:
            layer = _find_layer(page, name)
            if layer is not None:
                layer.Delete(0)

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def _visio_content_dirs():
    if sys.platform != "win32":
        return []
    roots = []
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            roots.extend(Path(base).glob("Microsoft Office/root/Office*/Visio Content/*"))
    return [root for root in roots if root.is_dir()]


def list_stencils(query: str = ""):
    needle = (query or "").lower()
    items = []
    for directory in _visio_content_dirs():
        for path in sorted(directory.glob("*.vssx")):
            if needle and needle not in path.name.lower() and needle not in path.stem.lower():
                continue
            items.append({"name": path.stem, "file": path.name, "path": str(path)})
    return {"stencils": items[:200]}


def list_templates(query: str = ""):
    needle = (query or "").lower()
    items = []
    for directory in _visio_content_dirs():
        for path in sorted(directory.glob("*.vstx")):
            if needle and needle not in path.name.lower() and needle not in path.stem.lower():
                continue
            items.append({"name": path.stem, "file": path.name, "path": str(path)})
    return {"templates": items[:200]}


def _resolve_library_file(value: str, suffix: str) -> Path:
    path = Path(value)
    if path.exists():
        return path
    needle = path.name.lower()
    stem = path.stem.lower()
    for directory in _visio_content_dirs():
        for candidate in sorted(directory.glob(f"*{suffix}")):
            if candidate.name.lower() in {needle, stem, f"{stem}{suffix}"}:
                return candidate
    raise ValueError(f"未找到 {value}")


def list_masters(stencil: str):
    path = _resolve_library_file(stencil, ".vssx")
    if not path.exists():
        raise ValueError(f"未找到 {stencil}")
    with zipfile.ZipFile(path) as archive:
        if "visio/masters/masters.xml" not in archive.namelist():
            raise ValueError("Stencil 中没有 Master")
        root = fromstring(archive.read("visio/masters/masters.xml"))
    masters = [
        {"name": item.get("Name"), "name_u": item.get("NameU")}
        for item in root.findall("./{*}Master")
    ]
    return {"name": path.stem, "path": str(path), "masters": masters}


def _use_document(path: Path):
    if not available():
        raise VisioUnavailable("未检测到 Microsoft Visio")
    win32com = _load_win32com()
    folder = Path(tempfile.mkdtemp(prefix="prism-library-"))
    doc = None
    visio = None
    pid = None
    try:
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
        visio.Visible = False
        visio.AlertResponse = 7
        doc = visio.Documents.Add(str(path))
        output = folder / "output.vsdx"
        doc.SaveAs(str(output))
        doc.Saved = True
        return output.read_bytes()
    finally:
        if doc is not None:
            try:
                doc.Close()
            except Exception:
                pass
            doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        time.sleep(0.2)
        shutil.rmtree(folder, ignore_errors=True)


def use_template(template: str) -> tuple[str, bytes]:
    path = _resolve_library_file(template, ".vstx")
    return "vsdx", _use_document(path)


def use_master(stencil: str, master: str) -> tuple[str, bytes]:
    path = _resolve_library_file(stencil, ".vssx")
    if not available():
        raise VisioUnavailable("未检测到 Microsoft Visio")
    win32com = _load_win32com()
    folder = Path(tempfile.mkdtemp(prefix="prism-master-"))
    doc = None
    stencil_doc = None
    visio = None
    pid = None
    try:
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
        visio.Visible = False
        visio.AlertResponse = 7
        doc = visio.Documents.Add("")
        stencil_doc = visio.Documents.OpenEx(str(path), 74)
        master_obj = stencil_doc.Masters.ItemU(master)
        page = doc.Pages.Item(1)
        width = page.PageSheet.CellsU("PageWidth").ResultIU
        height = page.PageSheet.CellsU("PageHeight").ResultIU
        page.Drop(master_obj, width / 2, height / 2)
        master_obj = None
        page = None
        output = folder / "output.vsdx"
        doc.SaveAs(str(output))
        doc.Saved = True
        binary = output.read_bytes()
        return "vsdx", binary
    finally:
        if stencil_doc is not None:
            try:
                stencil_doc.Close()
            except Exception:
                pass
            stencil_doc = None
        if doc is not None:
            try:
                doc.Close()
            except Exception:
                pass
            doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        time.sleep(0.2)
        shutil.rmtree(folder, ignore_errors=True)


def _shape_bounds(shape):
    try:
        left, bottom, right, top = shape.BoundingBox(4)
    except Exception:
        return None
    if right <= left or top <= bottom:
        return None
    return left, bottom, right, top


def _content_bounds(page, exclude_prefixes=("PrismBackground",)):
    left = bottom = float("inf")
    right = top = float("-inf")
    for shape in page.Shapes:
        name = shape.NameU or ""
        if any(name.startswith(prefix) for prefix in exclude_prefixes):
            continue
        bounds = _shape_bounds(shape)
        if bounds is None:
            continue
        item_left, item_bottom, item_right, item_top = bounds
        left = min(left, item_left)
        bottom = min(bottom, item_bottom)
        right = max(right, item_right)
        top = max(top, item_top)
    if left == float("inf"):
        return None
    return left, bottom, right, top


def _find_shape(page, name):
    for shape in page.Shapes:
        if shape.NameU == name:
            return shape
    return None


def _remove_shapes(page, prefixes):
    for shape in list(page.Shapes):
        name = shape.NameU or ""
        if any(name.startswith(prefix) for prefix in prefixes):
            shape.Delete()


def _resize_background(shape, width, height):
    shape.CellsU("PinX").FormulaU = f"{width / 2} in"
    shape.CellsU("PinY").FormulaU = f"{height / 2} in"
    shape.CellsU("Width").FormulaU = f"{width} in"
    shape.CellsU("Height").FormulaU = f"{height} in"
    shape.CellsU("LocPinX").FormulaU = f"{width / 2} in"
    shape.CellsU("LocPinY").FormulaU = f"{height / 2} in"


def _ensure_background(page, color, width, height):
    existing = _find_shape(page, "PrismBackground")
    if not color:
        if existing is not None:
            existing.Delete()
        return
    if existing is None:
        existing = page.DrawRectangle(0, 0, width, height)
        existing.NameU = "PrismBackground"
    else:
        _resize_background(existing, width, height)
    existing.CellsU("FillPattern").FormulaU = "1"
    existing.CellsU("FillForegnd").FormulaU = _rgb(color)
    existing.CellsU("LinePattern").FormulaU = "0"
    existing.SendToBack()


def _draw_text_box(page, name, left, bottom, right, top, text, points=11, bold=True, family=None, align=0):
    shape = page.DrawRectangle(left, bottom, right, top)
    shape.NameU = name
    shape.Text = text
    shape.CellsU("FillPattern").FormulaU = "0"
    shape.CellsU("LinePattern").FormulaU = "0"
    shape.CellsU("Char.Size").FormulaU = f"{float(points)} pt"
    shape.CellsU("Char.Style").FormulaU = "1" if bold else "0"
    shape.CellsU("Para.HorzAlign").FormulaU = str(align)
    shape.CellsU("VerticalAlign").FormulaU = "1"
    if family:
        shape.CellsU("Char.Font").FormulaU = f'FONT("{family}")'
    return shape


def _draw_swatch(page, name, left, bottom, right, top, color):
    shape = page.DrawRectangle(left, bottom, right, top)
    shape.NameU = name
    shape.CellsU("FillPattern").FormulaU = "1"
    shape.CellsU("FillForegnd").FormulaU = _rgb(color)
    shape.CellsU("LinePattern").FormulaU = "0"
    return shape


def set_connector_route(body: bytes, route: str):
    if route not in {"orthogonal", "straight", "curved", "center"}:
        raise ValueError("route 必须是 orthogonal、straight、curved 或 center")
    pages = _flow_pages(body)

    def action(doc):
        for page in doc.Pages:
            page.PageSheet.CellsU("RouteStyle").FormulaU = "1" if route == "curved" else str(_ROUTE_STYLES[route])
            for connector in _connector_shapes(page):
                connector.CellsU("ShapeRouteStyle").FormulaU = "0"
                if route == "straight":
                    connector.CellsU("ConLineRouteExt").FormulaU = "1"
                elif route == "curved":
                    connector.CellsU("ConLineRouteExt").FormulaU = "2"
                else:
                    connector.CellsU("ConLineRouteExt").FormulaU = "0"

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def glue_connectors(body: bytes):
    pages = _flow_pages(body)

    def action(doc):
        for page_index, flow in enumerate(pages, 1):
            page = doc.Pages.Item(page_index)
            connectors = _connector_shapes(page)
            nodes = _node_shapes(page)
            node_positions = {node.get("id"): index for index, node in enumerate(flow.get("nodes") or [])}
            for edge_index, edge in enumerate(flow.get("edges") or []):
                if edge_index >= len(connectors):
                    raise ValueError("连线数量与流程不匹配")
                start = nodes[node_positions[edge["from"]]]
                end = nodes[node_positions[edge["to"]]]
                connector = connectors[edge_index]
                connector.CellsU("BeginX").GlueTo(start.CellsU("PinX"))
                connector.CellsU("EndX").GlueTo(end.CellsU("PinX"))

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def fit_page(body: bytes):
    pages = _flow_pages(body)

    def action(doc):
        for page in doc.Pages:
            bounds = _content_bounds(page)
            if bounds is None:
                continue
            _, _, right, top = bounds
            width = max(right, 1.0) + 0.25
            height = max(top, 1.0) + 0.25
            try:
                page.AutoSize = False
            except Exception:
                pass
            page.PageSheet.CellsU("PageWidth").FormulaU = f"{width} in"
            page.PageSheet.CellsU("PageHeight").FormulaU = f"{height} in"
            background = _find_shape(page, "PrismBackground")
            if background is not None:
                _resize_background(background, width, height)

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def apply_theme(body: bytes, theme: str, family: str, points: int):
    if theme not in _THEMES:
        raise ValueError("theme 必须是 default、blue、green、warm 或 dark")
    pages = _flow_pages(body)
    colors = _THEMES[theme]

    def action(doc):
        for page_index, flow in enumerate(pages, 1):
            page = doc.Pages.Item(page_index)
            nodes = _node_shapes(page)
            for index, node in enumerate(flow.get("nodes") or []):
                if index >= len(nodes):
                    break
                kind = node.get("kind", "task")
                style = {
                    "fill": colors.get(kind, colors["task"]),
                    "line": colors["line"],
                    "text_color": colors["text"],
                    "font_size": float(points),
                }
                _apply_native_node_style(nodes[index], {"style": style})
                nodes[index].CellsU("Char.Style").FormulaU = "0"
                if family:
                    nodes[index].CellsU("Char.Font").FormulaU = f'FONT("{family}")'
            for connector in _connector_shapes(page):
                _apply_native_edge_style(connector, {"style": {"color": colors["edge"]}})
                connector.CellsU("Char.Color").FormulaU = _rgb(colors["text"])
                connector.CellsU("Char.Size").FormulaU = f"{float(points)} pt"
                connector.CellsU("Char.Style").FormulaU = "0"
                if family:
                    connector.CellsU("Char.Font").FormulaU = f'FONT("{family}")'
            for shape in page.Shapes:
                name = shape.NameU or ""
                if name == "PrismWaypointEdge":
                    shape.CellsU("LineColor").FormulaU = _rgb(colors["edge"])
                elif name == "PrismWaypointLabel":
                    shape.CellsU("Char.Color").FormulaU = _rgb(colors["text"])
                    shape.CellsU("Char.Size").FormulaU = f"{float(points)} pt"
                    shape.CellsU("Char.Style").FormulaU = "0"
                    if family:
                        shape.CellsU("Char.Font").FormulaU = f'FONT("{family}")'

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def set_page(body: bytes, paper: str, orientation: str, margin, page_width, page_height, header: str, footer: str, background: str):
    if paper == "custom":
        if not page_width or not page_height:
            raise ValueError("自定义纸张需要 page_width 和 page_height")
        width, height = float(page_width), float(page_height)
    elif paper in _PAPER_SIZES:
        width, height = _PAPER_SIZES[paper]
    else:
        raise ValueError("paper 必须是 A3、A4、A5、Letter、Legal 或 custom")
    if orientation == "landscape":
        if width < height:
            width, height = height, width
    elif orientation == "portrait":
        if width > height:
            width, height = height, width
    else:
        raise ValueError("orientation 必须是 portrait 或 landscape")
    pages = _flow_pages(body)

    def action(doc):
        for page in doc.Pages:
            try:
                page.AutoSize = False
            except Exception:
                pass
            page.PageSheet.CellsU("PageWidth").FormulaU = f"{width} in"
            page.PageSheet.CellsU("PageHeight").FormulaU = f"{height} in"
            page.PageSheet.CellsU("PrintPageOrientation").FormulaU = "2" if width > height else "1"
            if margin is not None:
                for cell in ("PageLeftMargin", "PageRightMargin", "PageTopMargin", "PageBottomMargin"):
                    page.PageSheet.CellsU(cell).FormulaU = f"{float(margin)} mm"
            _ensure_background(page, background, width, height)
        doc.HeaderCenter = header or ""
        doc.HeaderLeft = ""
        doc.HeaderRight = ""
        doc.FooterCenter = footer or ""
        doc.FooterLeft = ""
        doc.FooterRight = ""

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def add_title(body: bytes, page_number: int, text: str, points: int):
    pages = _flow_pages(body)
    if not isinstance(page_number, int) or not 1 <= page_number <= len(pages):
        raise ValueError("页码超出范围")

    def action(doc):
        page = doc.Pages.Item(page_number)
        try:
            page.AutoSize = False
        except Exception:
            pass
        _remove_shapes(page, ("PrismTitle",))
        bounds = _content_bounds(page, ("PrismBackground", "PrismTitle", "PrismLegend"))
        page_width = page.PageSheet.CellsU("PageWidth").ResultIU
        page_height = page.PageSheet.CellsU("PageHeight").ResultIU
        content_top = bounds[3] if bounds is not None else page_height - 0.5
        top = content_top + 0.75
        if top > page_height:
            page_height = top + 0.2
            page.PageSheet.CellsU("PageHeight").FormulaU = f"{page_height} in"
        width = max(0.5, min(8.0, page_width - 0.5))
        left = (page_width - width) / 2
        _draw_text_box(
            page,
            "PrismTitle",
            left,
            top - 0.5,
            left + width,
            top,
            text,
            points,
            True,
            align=1,
        )

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def add_legend(body: bytes, page_number: int, legend_mode: str):
    pages = _flow_pages(body)
    if not isinstance(page_number, int) or not 1 <= page_number <= len(pages):
        raise ValueError("页码超出范围")
    if legend_mode not in {"lanes", "kinds", "all"}:
        raise ValueError("legend_mode 必须是 lanes、kinds 或 all")
    flow = pages[page_number - 1]
    entries = []
    if legend_mode in {"lanes", "all"}:
        for index, lane in enumerate(flow.get("lanes") or []):
            entries.append((lane, "#F7FAFC" if index % 2 == 0 else "#EDF5FB"))
    if legend_mode in {"kinds", "all"}:
        labels = {"start": "开始", "end": "结束", "task": "任务", "decision": "判断"}
        for kind in ("start", "end", "task", "decision"):
            entries.append((labels[kind], _KIND_FILL[kind]))

    def action(doc):
        page = doc.Pages.Item(page_number)
        try:
            page.AutoSize = False
        except Exception:
            pass
        _remove_shapes(page, ("PrismLegend",))
        bounds = _content_bounds(page, ("PrismBackground", "PrismTitle", "PrismLegend"))
        page_width = page.PageSheet.CellsU("PageWidth").ResultIU
        page_height = page.PageSheet.CellsU("PageHeight").ResultIU
        content_right = bounds[2] if bounds is not None else page_width - 1.0
        content_top = bounds[3] if bounds is not None else page_height - 0.5
        width = 2.8
        row_height = 0.32
        height = 0.4 + 0.4 + len(entries) * row_height + 0.2
        left = content_right + 0.3
        top = max(content_top, height + 0.2)
        if left + width + 0.2 > page_width:
            page_width = left + width + 0.2
            page.PageSheet.CellsU("PageWidth").FormulaU = f"{page_width} in"
        if top > page_height:
            page_height = top + 0.2
            page.PageSheet.CellsU("PageHeight").FormulaU = f"{page_height} in"
        _draw_text_box(page, "PrismLegendTitle", left, top - 0.4, left + width, top, "图例", 11, True, align=0)
        y = top - 0.4
        for label, color in entries:
            center = y - row_height / 2
            _draw_swatch(page, "PrismLegendSwatch", left + 0.2, center - 0.12, left + 0.45, center + 0.12, color)
            _draw_text_box(
                page,
                "PrismLegendText",
                left + 0.55,
                center - 0.15,
                left + width - 0.2,
                center + 0.15,
                str(label),
                9,
                False,
            )
            y -= row_height

    updated = _modify_document(body, action)
    return "vsdx", _inject_flow(updated, _flow_payload(pages))


def _copy_document_properties(source, target) -> None:
    for attr in (
        "HeaderLeft",
        "HeaderCenter",
        "HeaderRight",
        "FooterLeft",
        "FooterCenter",
        "FooterRight",
        "HeaderMargin",
        "FooterMargin",
        "HeaderFooterColor",
        "HeaderFooterFont",
    ):
        try:
            setattr(target, attr, getattr(source, attr))
        except Exception as exc:
            # 单个页面设置项复制不过去时不能装作复制了：页眉页脚会跟原文件对不上。
            logger.warning(
                "visio page setup attribute not copied",
                extra={"fields": {"phase": "copy_page_setup", "attr": attr, "reason": str(exc)}},
            )


def _copy_page_setup(source_page, target_page) -> None:
    try:
        target_page.AutoSize = False
    except Exception:
        pass
    for cell in (
        "PageWidth",
        "PageHeight",
        "PrintPageOrientation",
        "PageLeftMargin",
        "PageRightMargin",
        "PageTopMargin",
        "PageBottomMargin",
        "RouteStyle",
    ):
        try:
            target_page.PageSheet.CellsU(cell).FormulaU = source_page.PageSheet.CellsU(cell).FormulaU
        except Exception:
            pass


def _copy_cells(source_shape, target_shape, cells, skip) -> None:
    for cell in cells:
        if cell in skip:
            continue
        try:
            if target_shape.CellExistsU(cell, 0):
                target_shape.CellsU(cell).FormulaU = source_shape.CellsU(cell).FormulaU
        except Exception:
            pass


def _node_style_skip(style) -> set:
    skip: set[str] = set()
    if "fill" in style:
        skip.update(("FillForegnd", "FillPattern"))
    if "line" in style:
        skip.update(("LineColor", "LinePattern"))
    if "line_width" in style:
        skip.add("LineWeight")
    if "text_color" in style:
        skip.add("Char.Color")
    if "font_size" in style:
        skip.add("Char.Size")
    if "bold" in style:
        skip.add("Char.Style")
    return skip


def _edge_style_skip(style) -> set:
    skip = set()
    if "color" in style:
        skip.add("LineColor")
    if "line_width" in style:
        skip.add("LineWeight")
    if "dash" in style:
        skip.add("LinePattern")
    if "arrow" in style:
        skip.update(("BeginArrow", "EndArrow"))
    return skip


def _copy_page_layers(source_page, target_page) -> None:
    for layer in source_page.Layers:
        if _find_layer(target_page, layer.Name) is None:
            target_page.Layers.Add(layer.Name)


def _copy_shape_layers(source_shape, target_page, target_shape) -> None:
    for index in range(1, source_shape.LayerCount + 1):
        name = source_shape.Layer(index).Name
        layer = _find_layer(target_page, name)
        if layer is None:
            layer = target_page.Layers.Add(name)
        layer.Add(target_shape, 1)


def _copy_native_extras(source_shape, target_page, target_shape) -> None:
    _copy_shape_layers(source_shape, target_page, target_shape)
    try:
        for index in range(1, source_shape.Comments.Count + 1):
            target_shape.Comments.Add(source_shape.Comments.Item(index).Text)
    except Exception:
        pass
    try:
        for hyperlink in source_shape.Hyperlinks:
            target_link = target_shape.AddHyperlink()
            for attr in ("Address", "SubAddress", "Description", "ExtraInfo", "Frame", "NewWindow"):
                try:
                    setattr(target_link, attr, getattr(hyperlink, attr))
                except Exception:
                    pass
    except Exception:
        pass


def _copy_native_state(source_doc, target_doc, source_pages, target_pages) -> None:
    _copy_document_properties(source_doc, target_doc)
    for page_index in range(1, min(len(source_pages), len(target_pages)) + 1):
        source_page = source_doc.Pages.Item(page_index)
        target_page = target_doc.Pages.Item(page_index)
        source_flow = source_pages[page_index - 1]
        target_flow = target_pages[page_index - 1]
        _copy_page_setup(source_page, target_page)
        _copy_page_layers(source_page, target_page)
        source_nodes = _node_shapes(source_page)
        target_nodes = _node_shapes(target_page)
        source_node_index = {
            node.get("id"): index for index, node in enumerate(source_flow.get("nodes") or [])
        }
        target_node_index = {
            node.get("id"): index for index, node in enumerate(target_flow.get("nodes") or [])
        }
        for node_id in source_node_index.keys() & target_node_index.keys():
            source_shape = source_nodes[source_node_index[node_id]]
            target_index = target_node_index[node_id]
            target_shape = target_nodes[target_index]
            target_node = (target_flow.get("nodes") or [])[target_index]
            _copy_cells(
                source_shape,
                target_shape,
                _NODE_STYLE_CELLS,
                _node_style_skip(target_node.get("style") or {}),
            )
            _copy_native_extras(source_shape, target_page, target_shape)
        source_edges = [
            (edge.get("from"), edge.get("to")) for edge in source_flow.get("edges") or []
        ]
        target_edges = [
            (edge.get("from"), edge.get("to")) for edge in target_flow.get("edges") or []
        ]
        source_connectors = _connector_shapes(source_page)
        target_connectors = _connector_shapes(target_page)
        source_edge_index = {key: index for index, key in enumerate(source_edges)}
        target_edge_index = {key: index for index, key in enumerate(target_edges)}
        for key in source_edge_index.keys() & target_edge_index.keys():
            source_shape = source_connectors[source_edge_index[key]]
            target_index = target_edge_index[key]
            target_shape = target_connectors[target_index]
            source_edge = (source_flow.get("edges") or [])[source_edge_index[key]]
            target_edge = (target_flow.get("edges") or [])[target_index]
            skip = _edge_style_skip(target_edge.get("style") or {})
            if source_edge.get("waypoints") or target_edge.get("waypoints"):
                skip.update(("LinePattern", "BeginArrow", "EndArrow"))
            _copy_cells(
                source_shape,
                target_shape,
                _EDGE_STYLE_CELLS,
                skip,
            )
            _copy_native_extras(source_shape, target_page, target_shape)
        for source_shape, target_shape in zip(_lane_shapes(source_page), _lane_shapes(target_page)):
            _copy_native_extras(source_shape, target_page, target_shape)


def _page_number(name: str) -> int:
    stem = name.rsplit("/", 1)[-1]
    try:
        return int(stem[4:-4])
    except Exception:
        return 0


def _copy_visual_page(source_data: bytes, target_data: bytes):
    source_root = fromstring(source_data)
    target_root = fromstring(target_data)
    source_shapes = source_root.find("./{*}Shapes")
    target_shapes = target_root.find("./{*}Shapes")
    if source_shapes is None or target_shapes is None:
        return target_data
    removed = False
    for shape in list(target_shapes):
        if (shape.get("NameU") or "").startswith(_VISUAL_SHAPE_PREFIXES):
            target_shapes.remove(shape)
            removed = True
    visual_shapes = [
        shape for shape in source_shapes if (shape.get("NameU") or "").startswith(_VISUAL_SHAPE_PREFIXES)
    ]
    if not visual_shapes:
        if not removed:
            return target_data
        return ET.tostring(target_root, encoding="utf-8", xml_declaration=True)
    ids: set[int] = set()
    for shape in target_shapes:
        raw_id = shape.get("ID")
        try:
            ids.add(int(raw_id))
        except (TypeError, ValueError):
            # ID 解析不出来就不能算数——漏掉一个已有 ID，新建的形状就可能与它撞号，
            # 撞号之后 Visio 打开文件会报结构错。
            logger.warning(
                "visio shape id not parseable",
                extra={"fields": {"phase": "clone_visual_shapes", "shape_id": str(raw_id)}},
            )
    next_id = max(ids, default=0) + 1
    while next_id in ids:
        next_id += 1
    for shape in visual_shapes:
        clone = copy.deepcopy(shape)
        clone.set("ID", str(next_id))
        next_id += 1
        clone.attrib.pop("UniqueID", None)
        for cell in list(clone.findall("./{*}Cell")):
            if cell.get("N") == "LayerMember":
                clone.remove(cell)
        if (clone.get("NameU") or "").startswith("PrismBackground"):
            target_shapes.insert(0, clone)
        else:
            target_shapes.append(clone)
    return ET.tostring(target_root, encoding="utf-8", xml_declaration=True)


def _copy_visual_shapes(source_body: bytes, target_body: bytes) -> bytes:
    ET.register_namespace("", "http://schemas.microsoft.com/office/visio/2012/main")
    ET.register_namespace("r", "http://schemas.openxmlformats.org/officeDocument/2006/relationships")
    with zipfile.ZipFile(io.BytesIO(source_body)) as source, zipfile.ZipFile(io.BytesIO(target_body)) as target:
        source_names = sorted(
            [
                name
                for name in source.namelist()
                if name.startswith("visio/pages/page") and name.endswith(".xml")
            ],
            key=_page_number,
        )
        target_names = sorted(
            [
                name
                for name in target.namelist()
                if name.startswith("visio/pages/page") and name.endswith(".xml")
            ],
            key=_page_number,
        )
        replacements = {}
        for source_name, target_name in zip(source_names, target_names):
            replacements[target_name] = _copy_visual_page(
                source.read(source_name), target.read(target_name)
            )
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as out:
            for item in target.infolist():
                data = replacements.get(item.filename)
                if data is None:
                    data = target.read(item.filename)
                out.writestr(item, data)
    return output.getvalue()


def apply_waypoints(body: bytes, pages) -> bytes:
    if not available():
        return body
    win32com = _load_win32com()
    folder = Path(tempfile.mkdtemp(prefix="prism-waypoints-"))
    path = folder / "waypoints.vsdx"
    path.write_bytes(body)
    doc = None
    visio = None
    pid = None
    try:
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
        visio.Visible = False
        visio.AlertResponse = 7
        doc = visio.Documents.Open(str(path))
        for index, flow in enumerate(pages, 1):
            _apply_page_waypoints(doc.Pages.Item(index), flow)
        doc.Save()
        doc.Saved = True
        doc.Close()
        doc = None
        result = path.read_bytes()
    except VisioUnavailable:
        raise
    except Exception as exc:
        raise VisioUnavailable(f"Visio 路径点应用失败：{exc}") from exc
    finally:
        if doc is not None:
            try:
                doc.Close()
            except Exception:
                pass
            doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        time.sleep(0.2)
        shutil.rmtree(folder, ignore_errors=True)
    return _inject_flow(result, _flow_payload(pages))


def _copy_header_footer(source_body: bytes, target_body: bytes) -> bytes:
    ET.register_namespace("", "http://schemas.microsoft.com/office/visio/2012/main")
    with zipfile.ZipFile(io.BytesIO(source_body)) as source, zipfile.ZipFile(io.BytesIO(target_body)) as target:
        if "visio/document.xml" not in source.namelist() or "visio/document.xml" not in target.namelist():
            return target_body
        source_root = fromstring(source.read("visio/document.xml"))
        target_root = fromstring(target.read("visio/document.xml"))
    source_header = source_root.find("./{*}HeaderFooter")
    target_header = target_root.find("./{*}HeaderFooter")
    if source_header is None:
        if target_header is not None:
            target_root.remove(target_header)
    else:
        clone = copy.deepcopy(source_header)
        if target_header is not None:
            index = list(target_root).index(target_header)
            target_root.remove(target_header)
            target_root.insert(index, clone)
        else:
            target_root.append(clone)
    document = ET.tostring(target_root, encoding="utf-8", xml_declaration=True)
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(target_body)) as target:
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as out:
            for item in target.infolist():
                data = document if item.filename == "visio/document.xml" else target.read(item.filename)
                out.writestr(item, data)
    return output.getvalue()


def preserve_native_state(source_body: bytes, target_body: bytes) -> bytes:
    if not available():
        return target_body
    source_pages = _flow_pages(source_body)
    target_pages = _flow_pages(target_body)
    win32com = _load_win32com()
    folder = Path(tempfile.mkdtemp(prefix="prism-preserve-"))
    source_path = folder / "source.vsdx"
    target_path = folder / "target.vsdx"
    source_path.write_bytes(source_body)
    target_path.write_bytes(target_body)
    source_doc = None
    target_doc = None
    visio = None
    pid = None
    try:
        visio = win32com.DispatchEx("Visio.Application")
        pid = _process_id(visio)
        visio.Visible = False
        visio.AlertResponse = 7
        source_doc = visio.Documents.Open(str(source_path))
        target_doc = visio.Documents.Open(str(target_path))
        _copy_native_state(source_doc, target_doc, source_pages, target_pages)
        target_doc.Save()
        target_doc.Saved = True
        target_doc.Close()
        target_doc = None
        bytes_out = target_path.read_bytes()
    finally:
        if target_doc is not None:
            try:
                target_doc.Close()
            except Exception:
                pass
            target_doc = None
        if source_doc is not None:
            try:
                source_doc.Close()
            except Exception:
                pass
            source_doc = None
        if visio is not None:
            try:
                visio.Quit()
            except Exception:
                pass
            visio = None
        _wait_for_process(pid)
        time.sleep(0.2)
        shutil.rmtree(folder, ignore_errors=True)
    preserved = _copy_visual_shapes(source_body, bytes_out)
    # Visio may discard custom package parts on Save. Keep the edited graph.
    return _inject_flow(_copy_header_footer(source_body, preserved), _flow_payload(target_pages))


def _inject_flow(body: bytes, payload: Any) -> bytes:
    output = io.BytesIO()
    namespace = "http://schemas.openxmlformats.org/package/2006/content-types"
    with zipfile.ZipFile(io.BytesIO(body)) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            if item.filename in {"prism/flow.json", "prism/native.flag"}:
                continue
            data = source.read(item.filename)
            if item.filename == "[Content_Types].xml":
                root = fromstring(data)
                if not any(child.get("Extension") == "json" for child in root):
                    ET.SubElement(root, f"{{{namespace}}}Default", Extension="json", ContentType="application/json")
                if not any(child.get("Extension") == "flag" for child in root):
                    ET.SubElement(root, f"{{{namespace}}}Default", Extension="flag", ContentType="text/plain")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            target.writestr(item, data)
        target.writestr("prism/flow.json", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        target.writestr("prism/native.flag", b"1")
    return output.getvalue()
