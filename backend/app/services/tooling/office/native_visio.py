"""Optional native Visio generation through Microsoft Visio COM automation.

The rest of the Prism Visio engine writes VSDX packages directly and works on
any platform. This module adds a Windows-only path for callers that want real
Visio swimlane containers and dynamic connectors. It is deliberately optional:
callers fall back to the pure-Python generator when Visio is unavailable.
"""

from __future__ import annotations

import ctypes
import io
import json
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

from . import pro_graph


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
    kernel32 = ctypes.windll.kernel32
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
    for node in flow["nodes"]:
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
        _apply_native_node_style(shape, node)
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
        _apply_native_edge_style(connector, edge)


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
