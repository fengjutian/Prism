"""Grant-bound input collection and non-destructive file operations."""

import csv
import hashlib
import io
import json
import re
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_bytes

from . import (
    local_zip,
    native_visio,
    pro_documents,
    pro_excel,
    pro_formats,
    pro_graph,
    pro_visual,
    visio_imports,
)


def _manifest(files):
    return {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}


def _snapshot(data):
    with ZipFile(io.BytesIO(data)) as z:
        items = local_zip._entries(z)
        expected = json.loads(z.read(items.pop("prism-manifest.json")))
        files = {k: z.read(v) for k, v in items.items()}
        if not files or _manifest(files) != expected:
            raise ValueError
        return files


def pack(files):
    return "zip", local_zip._pack(files)[0][1]


def _files(op, a, paths, data):
    if op == "restore":
        return pack(_snapshot(data[0]))
    files = dict(zip(paths, data[: len(paths)], strict=True))
    if op == "tree":
        tree = {}
        for key in files:
            node = tree
            for part in PurePosixPath(key).parts:
                node = node.setdefault(part, {})
        return {"tree": tree}
    if op in ("find_large", "find_empty"):
        return {
            "matches": [
                {"path": k, "bytes": len(v)}
                for k, v in files.items()
                if (len(v) >= a["threshold"] if op == "find_large" else not v)
            ]
        }
    if op in ("manifest", "snapshot"):
        body = json.dumps(_manifest(files), ensure_ascii=False, indent=2).encode()
        if op == "manifest":
            return "json", body
        if "prism-manifest.json" in files or len(files) > 199:
            raise ValueError
        return pack({**files, "prism-manifest.json": body})
    if op in ("sync_plan", "incremental"):
        base = _snapshot(data[-1])
        changed = [k for k, v in files.items() if k in base and base[k] != v]
        added = sorted(files.keys() - base.keys())
        if op == "sync_plan":
            return {"added": added, "modified": changed, "missing": sorted(base.keys() - files.keys())}
        return pack({k: files[k] for k in added + changed})
    if op == "concat_text":
        return "txt", "\n\n".join(f"## {k}\n{v.decode('utf-8-sig')}" for k, v in files.items()).encode()
    result = {}
    remaining = 32 * 1024**2
    for i, (k, v) in enumerate(files.items(), 1):
        path = PurePosixPath(k)
        if op == "sequence":
            if "/" in a["prefix"] or "\\" in a["prefix"]:
                raise ValueError
            k = f"{a['prefix']}{i:04d}{path.suffix}"
        elif op == "flatten":
            k = path.name
        elif op == "replace_batch":
            v.decode("utf8")
            old, new = a["old"].encode(), a["new"].encode()
            if not old or len(v) + v.count(old) * (len(new) - len(old)) > remaining:
                raise ValueError
            v = v.replace(old, new)
        else:
            raise ValueError
        remaining -= len(v)
        if k in result:
            raise ValueError
        result[k] = v
    return pack(result)


_TYPES = {
    "pdf": "pdf",
    "word": "docx",
    "ppt": "pptx",
    "excel": "xlsx",
    "image": "png jpg jpeg webp",
    "ocr": "png jpg jpeg webp",
    "visio": "vsdx",
    "markdown": "md markdown",
    "html": "html htm",
    "epub": "epub",
    "text": "txt",
    "odt": "odt",
    "csv": "csv",
    "json": "json",
    "mermaid": "mmd mermaid txt",
    "bpmn": "bpmn xml",
}


def process(kind, op, a, grant):
    paths = a.get("files", a.get("paths", [a["path"]] if "path" in a else []))
    data = []
    budget = 32 * 1024**2
    if kind == "visio" and op.startswith("import_"):
        source = op.split("_", 1)[1]
    elif kind == "convert":
        source = op.split("_")[0]
    else:
        source = kind
    for path in [*paths, *([a["baseline"]] if "baseline" in a else [])]:
        if kind != "file" and Path(path).suffix.lower()[1:] not in _TYPES[source].split():
            raise ValueError
        body = read_local_bytes(path, grant_key=grant)
        budget -= len(body)
        if budget < 0:
            raise ValueError
        data.append(body)
    if kind == "file":
        return _files(op, a, paths, data)
    if kind == "visio" and op == "create_native_flow":
        return _native_create(a["flow"])
    if kind == "visio" and op == "create_native_flow_pages":
        return _native_create_pages(a["flow_pages"])
    if kind == "visio" and op == "flow_patch":
        return _patch_flow(a["patch"], data[0])
    if kind == "visio" and op in {
        "node_delete",
        "edge_delete",
        "node_rename",
        "lane_add",
        "lane_remove",
        "lane_rename",
        "lane_reorder",
    }:
        return _flow_edit(op, a, data[0])
    if kind == "visio" and op == "flow_diff":
        return _flow_diff(data[0], data[1])
    if kind == "visio" and op == "page_rename":
        return _native_page("page_rename", data[0], (a["page"], a["page_name"]))
    if kind == "visio" and op == "page_duplicate":
        return _native_page("page_duplicate", data[0], a["page"])
    if kind == "visio" and op == "import_json":
        return _import_pages(_import_call(visio_imports.import_json, data[0]))
    if kind == "visio" and op == "import_csv":
        return _import_flow(_import_call(visio_imports.import_csv, data[0]))
    if kind == "visio" and op == "import_mermaid":
        return _import_flow(_import_call(visio_imports.import_mermaid, data[0]))
    if kind == "visio" and op == "import_bpmn":
        return _import_flow(_import_call(visio_imports.import_bpmn, data[0]))
    if kind == "visio" and op == "render":
        return _render(data[0], a["page"])
    if kind == "visio" and op == "export_pdf":
        return _native_export(data[0], "pdf", a["pages"])
    if kind == "visio" and op == "export_png":
        return _native_export(data[0], "png", (a["page"], a["dpi"]))
    if kind == "visio" and op == "page_add":
        return _native_page("page_add", data[0], a["flow"])
    if kind == "visio" and op == "page_delete":
        return _native_page("page_delete", data[0], a["page"])
    if kind == "visio" and op == "page_reorder":
        return _native_page("page_reorder", data[0], a["order"])
    return {
        "word": pro_documents.word,
        "ppt": pro_documents.ppt,
        "excel": pro_excel.excel,
        "pdf": pro_visual.pdf,
        "image": pro_visual.image,
        "ocr": pro_visual.recognize,
        "convert": pro_formats.convert,
        "diagram": pro_graph.diagram,
        "visio": pro_graph.visio,
    }[kind](op, a, data)


def _import_call(parser, data):
    try:
        return parser(data)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _import_flow(flow):
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _native_create(flow)


def _import_pages(pages):
    if not pages:
        raise AppError(ErrorCode.VALIDATION_ERROR, "没有可导入的流程", status_code=422)
    for page in pages:
        result = pro_graph._validate_flow(page)
        if not result["valid"]:
            raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _native_create(pages[0]) if len(pages) == 1 else _native_create_pages(pages)


def _native_create(flow):
    try:
        return native_visio.create_flow(flow)
    except native_visio.VisioUnavailable:
        return pro_graph.visio("create_flow", {"flow": flow}, [])
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _native_create_pages(pages):
    try:
        return native_visio.create_flow_pages(pages)
    except native_visio.VisioUnavailable:
        if len(pages) == 1:
            return pro_graph.visio("create_flow", {"flow": pages[0]}, [])
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "生成原生多页 Visio 文件需要安装 Microsoft Visio；可改用 visio.create_flow 生成单页文件。",
            status_code=422,
        ) from None
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _render(body, page):
    try:
        return native_visio.export_png(body, page, 144)
    except native_visio.VisioUnavailable:
        try:
            return pro_graph.visio("export_svg", {"page": page}, [body])
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _native_export(body, fmt, value):
    try:
        if fmt == "pdf":
            return native_visio.export_pdf(body, value)
        page, dpi = value
        return native_visio.export_png(body, page, dpi)
    except native_visio.VisioUnavailable:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "导出 PDF/PNG 需要安装 Microsoft Visio；可改用 visio.export 生成 SVG。",
            status_code=422,
        ) from None
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _native_page(action, body, value):
    try:
        if action == "page_add":
            return native_visio.add_page(body, value)
        if action == "page_delete":
            return native_visio.delete_page(body, value)
        if action == "page_rename":
            return native_visio.rename_page(body, *value)
        if action == "page_duplicate":
            return native_visio.duplicate_page(body, value)
        return native_visio.reorder_pages(body, value)
    except native_visio.VisioUnavailable:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "页面管理需要安装 Microsoft Visio。",
            status_code=422,
        ) from None
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _read_flow(body):
    flow = pro_graph.visio("flow_read", {}, [body])
    if not isinstance(flow, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "无法读取流程图结构", status_code=422)
    if "pages" in flow:
        raise AppError(ErrorCode.VALIDATION_ERROR, "多页 flow 暂不支持结构化编辑，请使用 page_* 工具", status_code=422)
    return flow


def _apply_flow(flow, patch, body):
    try:
        updated = pro_graph.patch_flow(flow, patch)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    result = pro_graph._validate_flow(updated)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    if native_visio.is_native(body) and native_visio.available():
        try:
            return native_visio.create_flow(updated)
        except native_visio.VisioUnavailable:
            pass
    return pro_graph.visio("create_flow", {"flow": updated}, [])


def _flow_diff(first, second):
    left = _read_flow(first)
    right = _read_flow(second)
    left_nodes = {node.get("id"): node for node in left.get("nodes") or [] if isinstance(node, dict)}
    right_nodes = {node.get("id"): node for node in right.get("nodes") or [] if isinstance(node, dict)}
    left_edges = {
        (edge.get("from"), edge.get("to")): edge
        for edge in left.get("edges") or []
        if isinstance(edge, dict)
    }
    right_edges = {
        (edge.get("from"), edge.get("to")): edge
        for edge in right.get("edges") or []
        if isinstance(edge, dict)
    }
    node_changes = {
        "added": [node_id for node_id in right_nodes if node_id not in left_nodes],
        "removed": [node_id for node_id in left_nodes if node_id not in right_nodes],
        "changed": [],
    }
    for node_id in left_nodes.keys() & right_nodes.keys():
        changes = {}
        for field in ("text", "lane", "kind", "alt"):
            if left_nodes[node_id].get(field) != right_nodes[node_id].get(field):
                changes[field] = {
                    "first": left_nodes[node_id].get(field),
                    "second": right_nodes[node_id].get(field),
                }
        if changes:
            node_changes["changed"].append({"id": node_id, "changes": changes})
    edge_changes = {
        "added": [{"from": key[0], "to": key[1]} for key in right_edges if key not in left_edges],
        "removed": [{"from": key[0], "to": key[1]} for key in left_edges if key not in right_edges],
        "changed": [],
    }
    for key in left_edges.keys() & right_edges.keys():
        changes = {}
        for field in ("label", "alt"):
            if left_edges[key].get(field) != right_edges[key].get(field):
                changes[field] = {
                    "first": left_edges[key].get(field),
                    "second": right_edges[key].get(field),
                }
        if changes:
            edge_changes["changed"].append({"from": key[0], "to": key[1], "changes": changes})
    left_lanes = left.get("lanes") or []
    right_lanes = right.get("lanes") or []
    title_changed = left.get("title") != right.get("title")
    same = (
        not title_changed
        and left_lanes == right_lanes
        and not node_changes["added"]
        and not node_changes["removed"]
        and not node_changes["changed"]
        and not edge_changes["added"]
        and not edge_changes["removed"]
        and not edge_changes["changed"]
    )
    return {
        "same": same,
        "title": {"first": left.get("title"), "second": right.get("title")},
        "lanes": {"first": left_lanes, "second": right_lanes, "equal": left_lanes == right_lanes},
        "nodes": node_changes,
        "edges": edge_changes,
    }


def _patch_flow(patch, body):
    return _apply_flow(_read_flow(body), patch, body)


def _flow_edit(op, a, body):
    flow = _read_flow(body)
    nodes = flow.get("nodes") or []
    lanes = list(flow.get("lanes") or [])
    node_ids = {node.get("id") for node in nodes}
    if op == "node_delete":
        if a["node"] not in node_ids:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"节点不存在：{a['node']}", status_code=422)
        return _apply_flow(flow, {"nodes_remove": [a["node"]]}, body)
    if op == "edge_delete":
        edge = a["edge"]
        if not any(
            item.get("from") == edge["from"] and item.get("to") == edge["to"]
            for item in flow.get("edges", [])
        ):
            raise AppError(ErrorCode.VALIDATION_ERROR, "连线不存在", status_code=422)
        return _apply_flow(flow, {"edges_remove": [edge]}, body)
    if op == "node_rename":
        return _apply_flow(flow, {"nodes_update": [{"id": a["node"], "text": a["text"]}]}, body)
    if op == "lane_add":
        return _apply_flow(flow, {"lanes": [*lanes, a["lane_name"]]}, body)
    if op in {"lane_remove", "lane_rename"}:
        index = a.get("index")
        if not isinstance(index, int) or not 1 <= index <= len(lanes):
            raise AppError(ErrorCode.VALIDATION_ERROR, "泳道序号超出范围", status_code=422)
    if op == "lane_remove":
        if len(lanes) <= 1:
            raise AppError(ErrorCode.VALIDATION_ERROR, "至少需要保留一个泳道", status_code=422)
        if any(node.get("lane") == index for node in nodes):
            raise AppError(ErrorCode.VALIDATION_ERROR, "该泳道仍有节点，请先移动或删除节点", status_code=422)
        new_lanes = [*lanes[: index - 1], *lanes[index:]]
        updates = [
            {"id": node["id"], "lane": node["lane"] - 1}
            for node in nodes
            if node.get("lane", 0) > index
        ]
        return _apply_flow(flow, {"lanes": new_lanes, "nodes_update": updates}, body)
    if op == "lane_rename":
        new_lanes = [*lanes]
        new_lanes[index - 1] = a["lane_name"]
        return _apply_flow(flow, {"lanes": new_lanes}, body)
    order = a["order"]
    if (
        not isinstance(order, list)
        or not all(isinstance(item, int) for item in order)
        or sorted(order) != list(range(1, len(lanes) + 1))
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "order 必须是 1 到当前泳道数的完整排列", status_code=422)
    new_lanes = [lanes[item - 1] for item in order]
    mapping = {old: new for new, old in enumerate(order, 1)}
    updates = [{"id": node["id"], "lane": mapping[node["lane"]]} for node in nodes]
    return _apply_flow(flow, {"lanes": new_lanes, "nodes_update": updates}, body)
