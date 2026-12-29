"""Grant-bound input collection and non-destructive file operations."""

import csv
import hashlib
import io
import json
import logging
import re
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
from prism_tools.engines.pro import pro_documents, pro_excel, pro_formats, pro_graph

from app.core.errors import AppError, ErrorCode
from app.services.tooling.office.local import local_zip
from app.services.tooling.office.pro import native_visio, pro_visual, visio_imports
from app.services.tooling.workspace.local_directory import read_local_bytes

logger = logging.getLogger(__name__)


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


def process(kind, op, a, grant, *, inputs=None):
    def read_input(path):
        if inputs and path in inputs:
            return inputs[path].read_bytes()
        return read_local_bytes(path, grant_key=grant)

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
        history = kind == "ppt" and op == "rollback" and Path(path).suffix.lower() == ".zip"
        if kind != "file" and not history and Path(path).suffix.lower()[1:] not in _TYPES[source].split():
            raise ValueError
        body = read_input(path)
        budget -= len(body)
        if budget < 0:
            raise ValueError
        data.append(body)
    if kind == "file":
        return _files(op, a, paths, data)
    if kind == "ppt" and op == "redesign":
        return pro_documents.ppt(op, a, data, read_image=read_input)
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
        "node_style",
        "edge_style",
        "node_move",
        "auto_layout",
        "align",
        "distribute",
        "lane_add",
        "lane_remove",
        "lane_rename",
        "lane_reorder",
    }:
        return _flow_edit(op, a, data[0])
    if kind == "visio" and op == "flow_diff":
        return _flow_diff(data[0], data[1])
    if kind == "visio" and op in {"flow_extract", "flow_extract_subflow"}:
        return _flow_extract(op, a, data[0])
    if kind == "visio" and op == "flow_merge":
        return _flow_merge(data[0], data[1])
    if kind == "visio" and op == "shape_data_get":
        return _shape_data_get(a["node"], data[0])
    if kind == "visio" and op == "shape_data_set":
        return _shape_data_set(a["node"], a["data"], data[0])
    if kind == "visio" and op == "set_alt_text":
        return _set_alt_text(a["alt_items"], data[0])
    if kind == "visio" and op == "add_comment":
        return _add_annotations("comments", a["annotations"], data[0])
    if kind == "visio" and op == "add_link":
        return _add_annotations("links", a["links"], data[0])
    if kind == "visio" and op == "audit":
        return _audit(data[0])
    if kind == "visio" and op == "page_rename":
        return _native_page("page_rename", data[0], (a["page"], a["page_name"]))
    if kind == "visio" and op == "page_duplicate":
        return _native_page("page_duplicate", data[0], a["page"])
    if kind == "visio" and op == "add_page_link":
        return _native_page(
            "add_page_link",
            data[0],
            (a["page"], a["node"], a["to_page"], a["text"]),
        )
    if kind == "visio" and op == "layer_list":
        return _native_page("layer_list", data[0], None)
    if kind == "visio" and op == "layer_add":
        return _native_page("layer_add", data[0], a["name"])
    if kind == "visio" and op == "layer_assign":
        return _native_page("layer_assign", data[0], (a["name"], a["targets"]))
    if kind == "visio" and op == "layer_delete":
        return _native_page("layer_delete", data[0], a["name"])
    if kind == "visio" and op == "connector_route":
        return _native_page("connector_route", data[0], a["route_style"])
    if kind == "visio" and op == "connector_waypoints":
        return _connector_waypoints(a["waypoints"], data[0])
    if kind == "visio" and op == "connector_glue":
        return _native_page("connector_glue", data[0], None)
    if kind == "visio" and op == "page_fit":
        return _native_page("page_fit", data[0], None)
    if kind == "visio" and op == "apply_theme":
        return _native_page("apply_theme", data[0], (a["theme"], a["family"], a["points"]))
    if kind == "visio" and op == "set_page":
        return _native_page(
            "set_page",
            data[0],
            (
                a["paper"],
                a["orientation"],
                a["page_margin"],
                a["page_width"],
                a["page_height"],
                a["header"],
                a["footer"],
                a["background"],
            ),
        )
    if kind == "visio" and op == "add_legend":
        return _native_page("add_legend", data[0], (a["page"], a["legend_mode"]))
    if kind == "visio" and op == "add_title":
        return _native_page("add_title", data[0], (a["page"], a["text"], a["points"]))
    if kind == "visio" and op == "stencil_list":
        return native_visio.list_stencils(a.get("query", ""))
    if kind == "visio" and op == "master_list":
        return _library_call(native_visio.list_masters, a["stencil"])
    if kind == "visio" and op == "master_use":
        return _library_call(native_visio.use_master, a["stencil"], a["master"])
    if kind == "visio" and op == "template_list":
        return native_visio.list_templates(a.get("query", ""))
    if kind == "visio" and op == "template_use":
        return _library_call(native_visio.use_template, a["template"])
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
    if kind == "visio" and op == "export_svg" and native_visio.is_native(data[0]):
        try:
            return native_visio.export_svg(data[0], a.get("page", 1))
        except native_visio.VisioUnavailable:
            # Keep the portable structured renderer available without Visio.
            return pro_graph.visio(op, a, data)
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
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
        if action == "add_page_link":
            return native_visio.add_page_link(body, *value)
        if action == "layer_list":
            return native_visio.list_layers(body)
        if action == "layer_add":
            return native_visio.add_layer(body, value)
        if action == "layer_assign":
            return native_visio.assign_layer(body, *value)
        if action == "layer_delete":
            return native_visio.delete_layer(body, value)
        if action == "connector_route":
            return native_visio.set_connector_route(body, value)
        if action == "connector_glue":
            return native_visio.glue_connectors(body)
        if action == "page_fit":
            return native_visio.fit_page(body)
        if action == "apply_theme":
            return native_visio.apply_theme(body, *value)
        if action == "set_page":
            return native_visio.set_page(body, *value)
        if action == "add_legend":
            return native_visio.add_legend(body, *value)
        if action == "add_title":
            return native_visio.add_title(body, *value)
        return native_visio.reorder_pages(body, value)
    except native_visio.VisioUnavailable:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "该操作需要安装 Microsoft Visio。",
            status_code=422,
        ) from None
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc


def _library_call(func, *args):
    try:
        return func(*args)
    except native_visio.VisioUnavailable:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            "该操作需要安装 Microsoft Visio。",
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


def _generate_flow(flow, body):
    if any(edge.get("waypoints") for edge in flow.get("edges") or []) and (
        not native_visio.is_native(body) or not native_visio.available()
    ):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "手工路径点需要原生 Visio 文件",
            status_code=422,
        )
    if native_visio.is_native(body) and native_visio.available():
        try:
            result = native_visio.create_flow(flow, with_waypoints=False)
        except native_visio.VisioUnavailable as exc:
            # 原生 Visio 不可用：退回图形引擎渲染。这条降级要留痕，否则
            # 「原生文件」与「渲染出来的图」在结果里长得一模一样，看不出区别。
            logger.warning(
                "visio native create unavailable, falling back to graph engine",
                extra={"fields": {"phase": "create_flow", "reason": str(exc)}},
            )
        else:
            try:
                preserved = native_visio.preserve_native_state(body, result[1])
            except Exception as exc:
                # 原文件里除流程结构之外的东西（母版、图层、自定义单元格）保不住，
                # 退回新建的结果——但要留痕，否则丢的是用户看不见的部分。
                logger.warning(
                    "visio native state not preserved",
                    extra={"fields": {"phase": "preserve_native_state", "reason": str(exc)}},
                    exc_info=True,
                )
                preserved = result[1]
            if any(edge.get("waypoints") for edge in flow.get("edges") or []):
                try:
                    preserved = native_visio.apply_waypoints(preserved, [flow])
                except Exception as exc:
                    # 路径点是调用方显式指定的几何。应用失败时不能静默丢——
                    # 那样产出的图看着是对的，连线形状却已经变了，用户无从察觉。
                    logger.exception(
                        "visio waypoints not applied",
                        extra={"fields": {"phase": "apply_waypoints"}},
                    )
                    raise AppError(
                        ErrorCode.TOOL_EXECUTION_FAILED,
                        f"流程图路径点应用失败：{exc}",
                        status_code=500,
                    ) from exc
            return result[0], preserved
    return pro_graph.visio("create_flow", {"flow": flow}, [])


def _apply_flow(flow, patch, body):
    try:
        updated = pro_graph.patch_flow(flow, patch)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc), status_code=422) from exc
    result = pro_graph._validate_flow(updated)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(updated, body)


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
        for field in ("text", "lane", "kind", "alt", "data", "style", "x", "y"):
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
        for field in ("label", "alt", "style", "waypoints"):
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


def _find_node(flow, node_id):
    node = next((node for node in flow.get("nodes") or [] if node.get("id") == node_id), None)
    if node is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"节点不存在：{node_id}", status_code=422)
    return node


def _find_edge(flow, source, target):
    edge = next(
        (
            edge
            for edge in flow.get("edges") or []
            if edge.get("from") == source and edge.get("to") == target
        ),
        None,
    )
    if edge is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, "连线不存在", status_code=422)
    return edge


def _node_geometry(body, flow):
    inspected = pro_graph.visio("inspect", {}, [body])
    pages = inspected.get("pages") or []
    if not pages:
        raise AppError(ErrorCode.VALIDATION_ERROR, "无法读取页面信息", status_code=422)
    shapes = [shape for shape in pages[0].get("shapes", []) if shape.get("node")]
    geometry = {}
    for index, node in enumerate(flow.get("nodes") or []):
        if index >= len(shapes):
            break
        shape = shapes[index]
        geometry[node["id"]] = {
            "x": float(shape.get("pinx") or 0),
            "y": float(shape.get("piny") or 0),
            "width": float(shape.get("width") or 0),
            "height": float(shape.get("height") or 0),
        }
    if len(geometry) != len(flow.get("nodes") or []):
        raise AppError(ErrorCode.VALIDATION_ERROR, "无法读取全部节点位置", status_code=422)
    return geometry


def _apply_positions(flow, body, positions):
    for node in flow.get("nodes") or []:
        if node.get("id") in positions:
            node["x"], node["y"] = positions[node["id"]]
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(flow, body)


def _node_style(node_id, style, body):
    flow = _read_flow(body)
    node = _find_node(flow, node_id)
    if style:
        node["style"] = {**(node.get("style") or {}), **style}
    else:
        node.pop("style", None)
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(flow, body)


def _edge_style(edge, style, body):
    flow = _read_flow(body)
    target = _find_edge(flow, edge.get("from"), edge.get("to"))
    if style:
        target["style"] = {**(target.get("style") or {}), **style}
    else:
        target.pop("style", None)
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(flow, body)


def _node_move(node_id, position, body):
    flow = _read_flow(body)
    _find_node(flow, node_id)
    geometry = _node_geometry(body, flow)
    positions = {item_id: (item["x"], item["y"]) for item_id, item in geometry.items()}
    positions[node_id] = (float(position["x"]), float(position["y"]))
    return _apply_positions(flow, body, positions)


def _auto_layout(body):
    flow = _read_flow(body)
    for node in flow.get("nodes") or []:
        node.pop("x", None)
        node.pop("y", None)
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(flow, body)


def _align_nodes(axis, body):
    flow = _read_flow(body)
    geometry = _node_geometry(body, flow)
    nodes = flow.get("nodes") or []
    positions = {node_id: (item["x"], item["y"]) for node_id, item in geometry.items()}
    if axis in {"left", "center", "right"}:
        left = min(geometry[node["id"]]["x"] - geometry[node["id"]]["width"] / 2 for node in nodes)
        right = max(geometry[node["id"]]["x"] + geometry[node["id"]]["width"] / 2 for node in nodes)
        center = sum(geometry[node["id"]]["x"] for node in nodes) / len(nodes)
        for node in nodes:
            x, y = positions[node["id"]]
            if axis == "left":
                x = left + geometry[node["id"]]["width"] / 2
            elif axis == "right":
                x = right - geometry[node["id"]]["width"] / 2
            else:
                x = center
            positions[node["id"]] = (x, y)
    elif axis in {"top", "middle", "bottom"}:
        top = max(geometry[node["id"]]["y"] + geometry[node["id"]]["height"] / 2 for node in nodes)
        bottom = min(geometry[node["id"]]["y"] - geometry[node["id"]]["height"] / 2 for node in nodes)
        middle = sum(geometry[node["id"]]["y"] for node in nodes) / len(nodes)
        for node in nodes:
            x, y = positions[node["id"]]
            if axis == "top":
                y = top - geometry[node["id"]]["height"] / 2
            elif axis == "bottom":
                y = bottom + geometry[node["id"]]["height"] / 2
            else:
                y = middle
            positions[node["id"]] = (x, y)
    else:
        raise AppError(ErrorCode.VALIDATION_ERROR, "align_axis 无效", status_code=422)
    return _apply_positions(flow, body, positions)


def _distribute_nodes(axis, body):
    flow = _read_flow(body)
    geometry = _node_geometry(body, flow)
    positions = {node_id: (item["x"], item["y"]) for node_id, item in geometry.items()}
    if axis == "vertical":
        ordered = sorted(flow.get("nodes") or [], key=lambda node: geometry[node["id"]]["y"], reverse=True)
        if len(ordered) > 2:
            top = geometry[ordered[0]["id"]]["y"]
            bottom = geometry[ordered[-1]["id"]]["y"]
            step = (top - bottom) / (len(ordered) - 1)
            for index, node in enumerate(ordered):
                positions[node["id"]] = (positions[node["id"]][0], top - step * index)
    elif axis == "horizontal":
        ordered = sorted(flow.get("nodes") or [], key=lambda node: geometry[node["id"]]["x"])
        if len(ordered) > 2:
            left = geometry[ordered[0]["id"]]["x"]
            right = geometry[ordered[-1]["id"]]["x"]
            step = (right - left) / (len(ordered) - 1)
            for index, node in enumerate(ordered):
                positions[node["id"]] = (left + step * index, positions[node["id"]][1])
    else:
        raise AppError(ErrorCode.VALIDATION_ERROR, "axis 必须是 horizontal 或 vertical", status_code=422)
    return _apply_positions(flow, body, positions)


def _connector_waypoints(items, body):
    if not native_visio.is_native(body):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "手工路径点需要原生 Visio 文件",
            status_code=422,
        )
    flow = _read_flow(body)
    for item in items:
        edge = _find_edge(flow, item.get("from"), item.get("to"))
        if item.get("points"):
            edge["waypoints"] = [dict(point) for point in item["points"]]
        else:
            edge.pop("waypoints", None)
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(flow, body)


def _set_alt_text(items, body):
    flow = _read_flow(body)
    lanes = flow.get("lanes") or []
    lane_alt = list(flow.get("lane_alt") or [])
    for item in items:
        kind = item.get("type")
        if kind == "node":
            node = _find_node(flow, item.get("id"))
            if item.get("alt"):
                node["alt"] = item["alt"]
            else:
                node.pop("alt", None)
        elif kind == "edge":
            edge = _find_edge(flow, item.get("from"), item.get("to"))
            if item.get("alt"):
                edge["alt"] = item["alt"]
            else:
                edge.pop("alt", None)
        elif kind == "lane":
            index = item.get("index")
            if not isinstance(index, int) or not 1 <= index <= len(lanes):
                raise AppError(ErrorCode.VALIDATION_ERROR, "泳道序号超出范围", status_code=422)
            while len(lane_alt) < len(lanes):
                lane_alt.append("")
            lane_alt[index - 1] = item.get("alt", "")
        else:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "alt_items.type 必须是 node、edge 或 lane",
                status_code=422,
            )
    flow["lane_alt"] = lane_alt
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(flow, body)


def _add_annotations(field, items, body):
    flow = _read_flow(body)
    entries = list(flow.get(field) or [])
    lanes = flow.get("lanes") or []
    for item in items:
        target = item.get("target")
        if target == "node":
            _find_node(flow, item.get("id"))
        elif target == "edge":
            _find_edge(flow, item.get("from"), item.get("to"))
        elif target == "lane":
            index = item.get("index")
            if not isinstance(index, int) or not 1 <= index <= len(lanes):
                raise AppError(ErrorCode.VALIDATION_ERROR, "泳道序号超出范围", status_code=422)
        elif target == "page":
            if item.get("page", 1) != 1:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "当前仅支持单页流程的页面级批注和链接",
                    status_code=422,
                )
        else:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "target 必须是 node、edge、lane 或 page",
                status_code=422,
            )
        entries.append(dict(item))
    flow[field] = entries
    result = pro_graph._validate_flow(flow)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    generated = _generate_flow(flow, body)
    if native_visio.is_native(generated[1]) and native_visio.available():
        try:
            return native_visio.add_annotations(generated[1], field, items, flow)
        except (native_visio.VisioUnavailable, ValueError) as exc:
            # 注释没写进原生文件，但流程结构里的条目已经写进去了。退回结构化结果，
            # 并留痕——否则调用方以为注释写成功了。
            logger.warning(
                "visio annotations not applied to native file",
                extra={"fields": {"phase": "add_annotations", "field": field, "reason": str(exc)}},
            )
    return generated


def _audit(body):
    checks = {
        "flow": pro_graph.visio("check_flow", {}, [body]),
        "lanes": pro_graph.visio("check_lanes", {}, [body]),
        "links": pro_graph.visio("check_links", {}, [body]),
        "overlap": pro_graph.visio("check_overlap", {}, [body]),
        "contrast": pro_graph.visio("check_contrast", {}, [body]),
        "reading_order": pro_graph.visio("check_reading_order", {}, [body]),
    }
    inspected = pro_graph.visio("inspect", {}, [body])
    flow = inspected.get("flow") or {}
    warnings = []
    if isinstance(flow, dict) and isinstance(flow.get("pages"), list):
        warnings.append("多页文件当前按首页检查连接、重叠和阅读顺序")
    return {
        "valid": all(check.get("valid", True) for check in checks.values()),
        "checks": checks,
        "pages": [
            {
                "id": page.get("id"),
                "name": page.get("name"),
                "width": page.get("width"),
                "height": page.get("height"),
            }
            for page in inspected.get("pages", [])
        ],
        "comments": inspected.get("comments", []),
        "links": inspected.get("links", []),
        "warnings": warnings,
    }


def _shape_data_get(node_id, body):
    flow = _read_flow(body)
    node = next((node for node in flow.get("nodes") or [] if node.get("id") == node_id), None)
    if node is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, f"节点不存在：{node_id}", status_code=422)
    return {"id": node_id, "data": node.get("data") or {}}


def _shape_data_set(node_id, data, body):
    flow = _read_flow(body)
    if not any(node.get("id") == node_id for node in flow.get("nodes") or []):
        raise AppError(ErrorCode.VALIDATION_ERROR, f"节点不存在：{node_id}", status_code=422)
    return _apply_flow(flow, {"nodes_update": [{"id": node_id, "data": data}]}, body)


def _flow_extract(op, a, body):
    flow = _read_flow(body)
    if op == "flow_extract":
        lanes = flow.get("lanes") or []
        index = a.get("index")
        if not isinstance(index, int) or not 1 <= index <= len(lanes):
            raise AppError(ErrorCode.VALIDATION_ERROR, "泳道序号超出范围", status_code=422)
        lane_name = lanes[index - 1]
        nodes = [
            {**node, "lane": 1}
            for node in flow.get("nodes") or []
            if node.get("lane") == index
        ]
        node_ids = {node.get("id") for node in nodes}
        edges = [
            edge
            for edge in flow.get("edges") or []
            if edge.get("from") in node_ids and edge.get("to") in node_ids
        ]
        extracted = {
            "title": f"{flow.get('title') or '流程'} - {lane_name}",
            "lanes": [lane_name],
            "nodes": nodes,
            "edges": edges,
        }
    else:
        node_id = a.get("node")
        nodes = flow.get("nodes") or []
        node_ids = {node.get("id") for node in nodes}
        if node_id not in node_ids:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"节点不存在：{node_id}", status_code=422)
        reachable = {node_id}
        while True:
            expanded = {
                edge.get("to")
                for edge in flow.get("edges") or []
                if edge.get("from") in reachable and edge.get("to") in node_ids
            }
            if expanded <= reachable:
                break
            reachable |= expanded
        nodes = [node for node in nodes if node.get("id") in reachable]
        edges = [
            edge
            for edge in flow.get("edges") or []
            if edge.get("from") in reachable and edge.get("to") in reachable
        ]
        extracted = {
            **flow,
            "title": f"{flow.get('title') or '流程'} - 子流程",
            "nodes": nodes,
            "edges": edges,
        }
    result = pro_graph._validate_flow(extracted)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(extracted, body)


def _flow_merge(first, second):
    left = _read_flow(first)
    right = _read_flow(second)
    lanes = list(left.get("lanes") or [])
    right_lane_map = {}
    for index, name in enumerate(right.get("lanes") or [], 1):
        if name in lanes:
            right_lane_map[index] = lanes.index(name) + 1
        else:
            lanes.append(name)
            right_lane_map[index] = len(lanes)
    nodes = [dict(node) for node in left.get("nodes") or []]
    seen_ids = {node.get("id") for node in nodes}
    for node in right.get("nodes") or []:
        if node.get("id") in seen_ids:
            continue
        copied = dict(node)
        copied["lane"] = right_lane_map.get(node.get("lane"), node.get("lane"))
        nodes.append(copied)
        seen_ids.add(copied.get("id"))
    edges = [dict(edge) for edge in left.get("edges") or []]
    seen_edges = {(edge.get("from"), edge.get("to")) for edge in edges}
    for edge in right.get("edges") or []:
        pair = (edge.get("from"), edge.get("to"))
        if pair in seen_edges:
            continue
        edges.append(dict(edge))
        seen_edges.add(pair)
    merged = {
        **left,
        "title": left.get("title") or right.get("title"),
        "lanes": lanes,
        "nodes": nodes,
        "edges": edges,
    }
    result = pro_graph._validate_flow(merged)
    if not result["valid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "；".join(result["errors"]), status_code=422)
    return _generate_flow(merged, first)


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
    if op == "node_style":
        return _node_style(a["node"], a["node_style"], body)
    if op == "edge_style":
        return _edge_style(a["edge"], a["edge_style"], body)
    if op == "node_move":
        return _node_move(a["node"], a["position"], body)
    if op == "auto_layout":
        return _auto_layout(body)
    if op == "align":
        return _align_nodes(a["align_axis"], body)
    if op == "distribute":
        return _distribute_nodes(a["axis"], body)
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
