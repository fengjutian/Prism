"""Static SVG diagrams and a small, round-trippable Visio subset."""

import io
import json
import math
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml.ElementTree import fromstring

from . import local_zip


def _xml(node):
    data = ET.tostring(node, encoding="utf-8", xml_declaration=True)
    fromstring(data)
    return data


def _svg(w, h):
    doc = ET.Element(
        "svg", xmlns="http://www.w3.org/2000/svg", width=str(w), height=str(h), viewBox=f"0 0 {w} {h}"
    )
    marker = ET.SubElement(
        ET.SubElement(doc, "defs"),
        "marker",
        id="arrow",
        markerWidth="8",
        markerHeight="8",
        refX="7",
        refY="4",
        orient="auto",
    )
    ET.SubElement(marker, "path", d="M0 0L8 4L0 8Z", fill="#38638a")
    return doc


def _shape(doc, tag, **attrs):
    return ET.SubElement(doc, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items()})


def _svg_title(element, text):
    if text:
        ET.SubElement(element, "title").text = str(text)


def _label(doc, x, y, text):
    _shape(
        doc, "text", x=x, y=y, text_anchor="middle", font_size=15, font_family="sans-serif", fill="#12304b"
    ).text = text


def _graph(op, nodes, edges, points=None):
    n = len(nodes)
    if any(not 1 <= i <= n or not 1 <= j <= n or i == j for i, j in edges):
        raise ValueError
    if op == "mermaid":
        lines = ["flowchart TD"]
        for i, node in enumerate(nodes, 1):
            text = re.sub(r"[^\w .-]", lambda m: f"#{ord(m[0])};", node)
            lines.append(f'  N{i}["{text}"]')
        lines.extend(f"  N{i} --> N{j}" for i, j in edges)
        return "mmd", "\n".join(lines).encode()
    size = max(180, max(map(len, nodes)) * 16 + 48)
    gap = size + 50
    if op == "network":
        radius = max(gap, math.ceil(gap * n / (2 * math.pi)))
        points = [
            (
                radius + gap / 2 + radius * math.cos(2 * math.pi * i / n),
                radius + 80 + radius * math.sin(2 * math.pi * i / n),
            )
            for i in range(n)
        ]
    elif op in ("organization", "architecture"):
        depth = [0] * n
        for _ in range(n):
            for i, j in edges:
                depth[j - 1] = max(depth[j - 1], depth[i - 1] + 1)
        if max(depth) >= n:
            raise ValueError
        points = [
            (
                (depth[:i].count(level) + 0.5 + (max(depth.count(k) for k in set(depth)) - depth.count(level)) / 2)
                * gap,
                level * 150 + 65,
            )
            for i, level in enumerate(depth)
        ]
    elif op == "swimlane":
        points = [((i + 0.5) * gap, 65 + 115 * i) for i in range(n)]
    else:
        grid = points or [(i % 3, i // 3) for i in range(n)]
        points = [((x + 0.5) * gap, 65 + y * 150) for x, y in grid]
    w, h = int(max(x for x, y in points) + gap / 2), int(max(y for x, y in points) + 65)
    doc = _svg(w, h)
    if op in ("swimlane", "architecture"):
        for i, y in enumerate(sorted({y for x, y in points})):
            _shape(doc, "rect", x=0, y=y - 55, width=w, height=110, fill="#edf5fb" if i % 2 else "#f7fafc")
    for i, j in edges:
        x, y = points[i - 1]
        u, v = points[j - 1]
        ratio = max(abs(u - x) / (size / 2), abs(v - y) / 35)
        if ratio <= 1:
            raise ValueError
        _shape(
            doc,
            "line",
            x1=x,
            y1=y,
            x2=u - (u - x) / ratio,
            y2=v - (v - y) / ratio,
            stroke="#38638a",
            stroke_width=1.5,
            marker_end="url(#arrow)",
        )
    for (x, y), text in zip(points, nodes, strict=True):
        if op == "network":
            _shape(doc, "ellipse", cx=x, cy=y, rx=size / 2, ry=35, fill="#e1f7ed", stroke="#227655")
        else:
            _shape(
                doc,
                "rect",
                x=x - size / 2,
                y=y - 35,
                width=size,
                height=70,
                rx=0 if op in ("uml", "er") else 10,
                fill="#e1effc",
                stroke="#38638a",
            )
        if op in ("uml", "er"):
            title, _, fields = text.partition("|")
            _label(doc, x, y - 13, title)
            _shape(doc, "line", x1=x - size / 2, y1=y, x2=x + size / 2, y2=y, stroke="#38638a")
            _label(doc, x, y + 22, fields)
            if op == "er":
                _shape(doc, "rect", x=x - size / 2, y=y - 35, width=6, height=70, fill="#007666")
        else:
            _label(doc, x, y + 5, text)
    return "svg", _xml(doc)


def diagram(op, a, data):
    if op != "gantt":
        return _graph(op, a["nodes"], a["edges"])
    tasks = a["tasks"]
    span = max(t["start"] + t["duration"] for t in tasks)
    left = max(len(t["label"]) for t in tasks) * 16 + 50
    doc = _svg(left + 840, len(tasks) * 52 + 55)
    for i, t in enumerate(tasks):
        y = i * 52 + 36
        _label(doc, left / 2, y + 20, t["label"])
        _shape(
            doc,
            "rect",
            x=left + t["start"] * 800 / span,
            y=y,
            width=t["duration"] * 800 / span,
            height=30,
            fill="#12826f",
            rx=4,
        )
    for j in range(0, span + 1, max(1, math.ceil(span / 10))):
        _label(doc, left + j * 800 / span, 19, str(j))
    return "svg", _xml(doc)


_NS = "http://schemas.microsoft.com/office/visio/2012/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _cells(parent, **values):
    for key, v in values.items():
        ET.SubElement(parent, "Cell", N=key, V=str(v))


def _vsdx(nodes, edges, cols):
    if not 1 <= len(nodes) <= 30 or len(edges) > 60:
        raise ValueError
    height = math.ceil(len(nodes) / cols) * 1.5 + 1
    pages = ET.Element("Pages", xmlns=_NS, **{"xmlns:r": _REL})
    page = ET.SubElement(pages, "Page", ID="0", Name="Prism", NameU="Prism")
    _cells(ET.SubElement(page, "PageSheet"), PageWidth=cols * 3.5, PageHeight=height)
    ET.SubElement(page, "Rel", {"r:id": "rId1"})
    root = ET.Element("PageContents", xmlns=_NS)
    shapes = ET.SubElement(root, "Shapes")
    coords = [(1.75 + 3.5 * (i % cols), height - 1 - 1.5 * (i // cols)) for i in range(len(nodes))]
    for k in range(len(nodes) + len(edges)):
        edge = k >= len(nodes)
        shape = ET.SubElement(
            shapes,
            "Shape",
            ID=str(k + 1),
            NameU="PrismEdge" if edge else "PrismBox",
            Type="Shape",
            LineStyle="0",
            FillStyle="0",
            TextStyle="0",
        )
        if edge:
            i, j = edges[k - len(nodes)]
            if not 1 <= i <= len(nodes) or not 1 <= j <= len(nodes) or i == j:
                raise ValueError
            x, y = coords[i - 1]
            u, v = coords[j - 1]
            dx, dy = u - x, v - y
            scale = max(abs(dx) / 1.35, abs(dy) / 0.4)
            x, y, u, v = x + dx / scale, y + dy / scale, u - dx / scale, v - dy / scale
            width = math.hypot(u - x, v - y)
            _cells(
                shape,
                PinX=(x + u) / 2,
                PinY=(y + v) / 2,
                Width=width,
                Height=0,
                LocPinX=width / 2,
                LocPinY=0,
                Angle=math.atan2(v - y, u - x),
                BeginX=x,
                BeginY=y,
                EndX=u,
                EndY=v,
                EndArrow=4,
                FillPattern=0,
            )
            points = [(0, 0), (width, 0)]
            shape.set("NameU", f"PrismEdge_{i}_{j}")
        else:
            x, y = coords[k]
            _cells(
                shape,
                PinX=x,
                PinY=y,
                Width=2.7,
                Height=0.8,
                LocPinX=1.35,
                LocPinY=0.4,
                FillForegnd="#DDEEFF",
                FillPattern=1,
            )
            points = [(0, 0), (2.7, 0), (2.7, 0.8), (0, 0.8), (0, 0)]
        _cells(shape, LineColor="#275578", LinePattern=1, LineWeight=0.015)
        geo = ET.SubElement(shape, "Section", N="Geometry", IX="0")
        for index, (px, py) in enumerate(points, 1):
            _cells(ET.SubElement(geo, "Row", IX=str(index), T="MoveTo" if index == 1 else "LineTo"), X=px, Y=py)
        if not edge:
            ET.SubElement(shape, "Text").text = nodes[k]
    return _write_vsdx(pages, root)


def _write_vsdx(pages, root, *, flow=None):
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:
        ct = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
        ET.SubElement(
            ct, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml"
        )
        if flow is not None:
            ET.SubElement(ct, "Default", Extension="json", ContentType="application/json")
        for key, kind in [("document", "drawing.main"), ("pages/pages", "pages"), ("pages/page1", "page")]:
            ET.SubElement(
                ct, "Override", PartName=f"/visio/{key}.xml", ContentType=f"application/vnd.ms-visio.{kind}+xml"
            )
        z.writestr("[Content_Types].xml", _xml(ct))
        for path, kind, target in [
            ("_rels/.rels", "document", "visio/document.xml"),
            ("visio/_rels/document.xml.rels", "pages", "pages/pages.xml"),
            ("visio/pages/_rels/pages.xml.rels", "page", "page1.xml"),
        ]:
            rel = ET.Element("Relationships", xmlns="http://schemas.openxmlformats.org/package/2006/relationships")
            ET.SubElement(
                rel,
                "Relationship",
                Id="rId1",
                Type=f"http://schemas.microsoft.com/visio/2010/relationships/{kind}",
                Target=target,
            )
            z.writestr(path, _xml(rel))
        z.writestr(
            "visio/document.xml",
            f'<VisioDocument xmlns="{_NS}"><StyleSheets>'
            '<StyleSheet ID="0" NameU="Normal"/></StyleSheets></VisioDocument>',
        )
        z.writestr("visio/pages/pages.xml", _xml(pages))
        z.writestr("visio/pages/page1.xml", _xml(root))
        if flow is not None:
            z.writestr("prism/flow.json", json.dumps(flow, ensure_ascii=False, separators=(",", ":")))
    return "vsdx", buf.getvalue()


_FLOW_KINDS = {"start", "end", "task", "decision"}
_FLOW_FILL = {
    "start": "#DDF5E4",
    "end": "#FBE3E3",
    "task": "#DDEEFF",
    "decision": "#FFF2CC",
}


def _vsdx_flow(flow):
    if not isinstance(flow, dict):
        raise ValueError
    lanes = flow.get("lanes")
    nodes = flow.get("nodes")
    edges = flow.get("edges") or []
    if (
        not isinstance(lanes, list)
        or not 1 <= len(lanes) <= 12
        or not isinstance(nodes, list)
        or not 1 <= len(nodes) <= 80
        or not isinstance(edges, list)
        or len(edges) > 160
    ):
        raise ValueError
    if any(not isinstance(lane, str) or not lane.strip() or len(lane) > 60 for lane in lanes):
        raise ValueError
    by_id = {}
    lane_nodes = [[] for _ in lanes]
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError
        node_id = node.get("id")
        text = node.get("text")
        lane = node.get("lane")
        kind = node.get("kind", "task")
        if (
            not isinstance(node_id, str)
            or not node_id
            or node_id in by_id
            or not isinstance(text, str)
            or not text.strip()
            or len(text) > 240
            or type(lane) is not int
            or not 1 <= lane <= len(lanes)
            or kind not in _FLOW_KINDS
        ):
            raise ValueError
        by_id[node_id] = node
        lane_nodes[lane - 1].append(node)
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("from") not in by_id or edge.get("to") not in by_id:
            raise ValueError
        if edge["from"] == edge["to"] or len(str(edge.get("label") or "")) > 120:
            raise ValueError
    max_rows = max(1, max((len(items) for items in lane_nodes), default=0))
    lane_width = 3.5
    width = len(lanes) * lane_width
    height = max_rows * 1.5 + 1.8
    positions = {
        node["id"]: ((lane_index + 0.5) * lane_width, height - 1.5 - row * 1.5)
        for lane_index, items in enumerate(lane_nodes)
        for row, node in enumerate(items)
    }
    pages = ET.Element("Pages", xmlns=_NS, **{"xmlns:r": _REL})
    page_name = str(flow.get("title") or "Prism")[:96] or "Prism"
    page = ET.SubElement(pages, "Page", ID="0", Name=page_name, NameU=page_name)
    _cells(ET.SubElement(page, "PageSheet"), PageWidth=width, PageHeight=height)
    ET.SubElement(page, "Rel", {"r:id": "rId1"})
    root = ET.Element("PageContents", xmlns=_NS)
    shapes = ET.SubElement(root, "Shapes")
    next_id = 1

    def new_shape(name):
        nonlocal next_id
        shape = ET.SubElement(
            shapes,
            "Shape",
            ID=str(next_id),
            NameU=name,
            Type="Shape",
            LineStyle="0",
            FillStyle="0",
            TextStyle="0",
        )
        next_id += 1
        return shape

    def geometry(shape, points):
        geo = ET.SubElement(shape, "Section", N="Geometry", IX="0")
        for index, (px, py) in enumerate(points, 1):
            _cells(ET.SubElement(geo, "Row", IX=str(index), T="MoveTo" if index == 1 else "LineTo"), X=px, Y=py)

    def alt_text(shape, text):
        if not text:
            return
        section = ET.SubElement(shape, "Section", N="User")
        row = ET.SubElement(section, "Row", N="visAltText")
        _cells(row, Value=str(text)[:240])

    for lane_index, lane in enumerate(lanes):
        background = new_shape("PrismLane")
        _cells(
            background,
            PinX=(lane_index + 0.5) * lane_width,
            PinY=height / 2,
            Width=lane_width,
            Height=height,
            LocPinX=lane_width / 2,
            LocPinY=height / 2,
            FillForegnd="#F7FAFC" if lane_index % 2 == 0 else "#EDF5FB",
            FillPattern=1,
            LineColor="#D6E0EC",
            LinePattern=1,
            LineWeight=0.01,
        )
        geometry(background, [(0, 0), (lane_width, 0), (lane_width, height), (0, height), (0, 0)])
        alt_text(background, f"泳道：{lane}")
        header_width, header_height = lane_width - 0.4, 0.45
        header = new_shape("PrismLaneLabel")
        _cells(
            header,
            PinX=(lane_index + 0.5) * lane_width,
            PinY=height - 0.45,
            Width=header_width,
            Height=header_height,
            LocPinX=header_width / 2,
            LocPinY=header_height / 2,
            FillForegnd="#E8F0FA",
            FillPattern=1,
            LineColor="#B9C8DA",
            LinePattern=1,
            LineWeight=0.01,
        )
        geometry(header, [(0, 0), (header_width, 0), (header_width, header_height), (0, header_height), (0, 0)])
        ET.SubElement(header, "Text").text = lane
        alt_text(header, f"泳道标题：{lane}")

    index_by_id = {node["id"]: index for index, node in enumerate(nodes, 1)}
    for node in nodes:
        x, y = positions[node["id"]]
        kind = node.get("kind", "task")
        shape = new_shape("PrismBox")
        _cells(
            shape,
            PinX=x,
            PinY=y,
            Width=2.7,
            Height=0.8,
            LocPinX=1.35,
            LocPinY=0.4,
            FillForegnd=_FLOW_FILL[kind],
            FillPattern=1,
        )
        _cells(shape, LineColor="#275578", LinePattern=1, LineWeight=0.015)
        if kind == "decision":
            geometry(shape, [(0, 0.4), (1.35, 0), (2.7, 0.4), (1.35, 0.8), (0, 0.4)])
        else:
            geometry(shape, [(0, 0), (2.7, 0), (2.7, 0.8), (0, 0.8), (0, 0)])
        ET.SubElement(shape, "Text").text = node["text"]
        alt_text(shape, node.get("alt") or node["text"])

    for edge in edges:
        x, y = positions[edge["from"]]
        u, v = positions[edge["to"]]
        dx, dy = u - x, v - y
        scale = max(abs(dx) / 1.35, abs(dy) / 0.4)
        if scale <= 0:
            raise ValueError
        x1, y1, x2, y2 = x + dx / scale, y + dy / scale, u - dx / scale, v - dy / scale
        length = math.hypot(x2 - x1, y2 - y1)
        shape = new_shape(f"PrismEdge_{index_by_id[edge['from']]}_{index_by_id[edge['to']]}")
        _cells(
            shape,
            PinX=(x1 + x2) / 2,
            PinY=(y1 + y2) / 2,
            Width=length,
            Height=0,
            LocPinX=length / 2,
            LocPinY=0,
            Angle=math.atan2(y2 - y1, x2 - x1),
            BeginX=x1,
            BeginY=y1,
            EndX=x2,
            EndY=y2,
            EndArrow=4,
            FillPattern=0,
        )
        _cells(shape, LineColor="#275578", LinePattern=1, LineWeight=0.015)
        geometry(shape, [(0, 0), (length, 0)])
        alt_text(shape, edge.get("alt") or edge.get("label") or f"{edge['from']} 到 {edge['to']}")
        if edge.get("label"):
            label = new_shape("PrismEdgeLabel")
            _cells(
                label,
                PinX=(x1 + x2) / 2,
                PinY=(y1 + y2) / 2,
                Width=1.4,
                Height=0.3,
                LocPinX=0.7,
                LocPinY=0.15,
                FillPattern=0,
                LinePattern=0,
            )
            geometry(label, [(0, 0), (1.4, 0), (1.4, 0.3), (0, 0.3), (0, 0)])
            ET.SubElement(label, "Text").text = edge["label"]
    normalized = {
        **({"title": flow["title"]} if flow.get("title") else {}),
        "lanes": lanes,
        "nodes": [
            {
                "id": node["id"],
                "text": node["text"],
                "lane": node["lane"],
                "kind": node.get("kind", "task"),
                **({"alt": node["alt"]} if node.get("alt") else {}),
            }
            for node in nodes
        ],
        "edges": [
            {
                "from": edge["from"],
                "to": edge["to"],
                **({"label": edge["label"]} if edge.get("label") else {}),
                **({"alt": edge["alt"]} if edge.get("alt") else {}),
            }
            for edge in edges
        ],
    }
    return _write_vsdx(pages, root, flow=normalized)


def _flow_from_records(records, cols):
    labels = [s["text"] or f"泳道{index}" for index, s in enumerate(
        (s for s in records if s["name"] == "PrismLaneLabel"), 1
    )]
    lanes = labels or [f"泳道{index}" for index in range(1, max(1, cols) + 1)]
    nodes = [
        {"id": f"n{index}", "text": s["text"], "lane": 1, "kind": "task"}
        for index, s in enumerate((s for s in records if s["name"] == "PrismBox"), 1)
    ]
    ids = [node["id"] for node in nodes]
    edges = []
    for s in records:
        match = re.fullmatch(r"PrismEdge_(\d+)_(\d+)", s["name"])
        if not match:
            continue
        start, end = int(match[1]), int(match[2])
        if 1 <= start <= len(ids) and 1 <= end <= len(ids):
            edges.append({"from": ids[start - 1], "to": ids[end - 1]})
    return {"lanes": lanes, "nodes": nodes, "edges": edges}


def _validate_flow(flow):
    errors, warnings = [], []
    if not isinstance(flow, dict):
        return {"valid": False, "errors": ["flow 必须是对象"], "warnings": []}
    lanes = flow.get("lanes")
    nodes = flow.get("nodes")
    edges = flow.get("edges", [])
    lane_count = len(lanes) if isinstance(lanes, list) else 0
    if not isinstance(lanes, list) or not lanes:
        errors.append("至少需要一个泳道")
    elif any(not isinstance(lane, str) or not lane.strip() for lane in lanes):
        errors.append("泳道名称不能为空")
    elif len(set(lanes)) != len(lanes):
        errors.append("泳道名称不能重复")
    if not isinstance(nodes, list) or not nodes:
        errors.append("至少需要一个节点")
        nodes = []
    if not isinstance(edges, list):
        errors.append("edges 必须是数组")
        edges = []
    ids = set()
    starts, ends, decisions = [], [], []
    for node in nodes:
        if not isinstance(node, dict):
            errors.append("节点必须是对象")
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            errors.append("节点缺少 id")
            continue
        if node_id in ids:
            errors.append(f"节点 id 重复：{node_id}")
        ids.add(node_id)
        kind = node.get("kind", "task")
        if kind not in _FLOW_KINDS:
            errors.append(f"节点 {node_id} 的类型无效：{kind}")
        elif kind == "start":
            starts.append(node_id)
        elif kind == "end":
            ends.append(node_id)
        else:
            if kind == "decision":
                decisions.append(node_id)
        lane = node.get("lane")
        if type(lane) is not int or not 1 <= lane <= lane_count:
            errors.append(f"节点 {node_id} 的泳道无效")
    pairs, outgoing = set(), {}
    for edge in edges:
        if not isinstance(edge, dict):
            errors.append("连线必须是对象")
            continue
        start, end = edge.get("from"), edge.get("to")
        if start not in ids:
            errors.append(f"连线起点不存在：{start}")
        if end not in ids:
            errors.append(f"连线终点不存在：{end}")
        if start == end:
            errors.append(f"连线不能连接节点自身：{start}")
        pair = (start, end)
        if pair in pairs:
            warnings.append(f"重复连线：{start} -> {end}")
        pairs.add(pair)
        outgoing.setdefault(start, []).append(edge)
    if not starts:
        warnings.append("没有开始节点")
    if not ends:
        warnings.append("没有结束节点")
    for node_id in decisions:
        outgoing_edges = outgoing.get(node_id, [])
        if not outgoing_edges:
            warnings.append(f"判断节点 {node_id} 没有出边")
        elif any(not str(edge.get("label") or "").strip() for edge in outgoing_edges):
            warnings.append(f"判断节点 {node_id} 存在未标注条件的出边")
    if starts:
        reachable = set(starts)
        while True:
            expanded = {edge.get("to") for edge in edges if edge.get("from") in reachable and edge.get("to") in ids}
            if expanded <= reachable:
                break
            reachable |= expanded
        for node_id in sorted(ids - reachable):
            warnings.append(f"节点 {node_id} 从开始节点不可达")
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def patch_flow(flow, patch):
    if not isinstance(flow, dict) or not isinstance(patch, dict):
        raise ValueError("flow 和 patch 必须是对象")
    updated = json.loads(json.dumps(flow))
    if "pages" in updated:
        raise ValueError("多页 flow 暂不支持增量修改")
    lanes = list(updated.get("lanes") or [])
    nodes = list(updated.get("nodes") or [])
    edges = list(updated.get("edges") or [])
    if "title" in patch:
        updated["title"] = patch["title"]
    if "lanes" in patch:
        lanes = list(patch["lanes"])
        updated["lanes"] = lanes
    by_id = {node["id"]: node for node in nodes if isinstance(node, dict) and "id" in node}
    for node in patch.get("nodes_add") or []:
        if node["id"] in by_id:
            raise ValueError(f"节点 {node['id']} 已存在")
        nodes.append(dict(node))
        by_id[node["id"]] = nodes[-1]
    for change in patch.get("nodes_update") or []:
        node = by_id.get(change["id"])
        if node is None:
            raise ValueError(f"节点不存在：{change['id']}")
        for key in ("text", "lane", "kind", "alt"):
            if key in change:
                node[key] = change[key]
    removed = set(patch.get("nodes_remove") or [])
    if removed:
        nodes = [node for node in nodes if node.get("id") not in removed]
        edges = [edge for edge in edges if edge.get("from") not in removed and edge.get("to") not in removed]
        by_id = {node["id"]: node for node in nodes}
    for edge in patch.get("edges_add") or []:
        if edge["from"] not in by_id or edge["to"] not in by_id:
            raise ValueError(f"连线引用了不存在的节点：{edge['from']} -> {edge['to']}")
        edges.append(dict(edge))
    for change in patch.get("edges_update") or []:
        edge = next(
            (item for item in edges if item.get("from") == change["from"] and item.get("to") == change["to"]),
            None,
        )
        if edge is None:
            raise ValueError(f"连线不存在：{change['from']} -> {change['to']}")
        for key in ("label", "alt"):
            if key in change:
                edge[key] = change[key]
    for change in patch.get("edges_remove") or []:
        edges = [
            edge
            for edge in edges
            if not (edge.get("from") == change["from"] and edge.get("to") == change["to"])
        ]
    updated["lanes"] = lanes
    updated["nodes"] = nodes
    updated["edges"] = edges
    return updated


def _check_flow(flow):
    if isinstance(flow, dict) and isinstance(flow.get("pages"), list):
        results = [{"page": index, **_check_flow(page)} for index, page in enumerate(flow["pages"], 1)]
        return {"valid": all(item["valid"] for item in results), "pages": results}
    result = _validate_flow(flow)
    if isinstance(flow, dict):
        result["nodes"] = len(flow.get("nodes") or [])
        result["edges"] = len(flow.get("edges") or [])
        result["lanes"] = len(flow.get("lanes") or [])
    return result


def _check_lanes(flow):
    if isinstance(flow, dict) and isinstance(flow.get("pages"), list):
        results = [{"page": index, **_check_lanes(page)} for index, page in enumerate(flow["pages"], 1)]
        return {"valid": all(item["valid"] for item in results), "pages": results}
    result = _validate_flow(flow)
    errors = list(result["errors"])
    warnings = list(result["warnings"])
    if not isinstance(flow, dict):
        return {"valid": False, "errors": errors, "warnings": warnings, "cross_lane_edges": [], "empty_lanes": []}
    lanes = flow.get("lanes") or []
    nodes = flow.get("nodes") or []
    node_by_id = {node.get("id"): node for node in nodes if isinstance(node, dict)}
    lane_names = {index: name for index, name in enumerate(lanes, 1)}
    cross_lane_edges = []
    for edge in flow.get("edges", []):
        if not isinstance(edge, dict):
            continue
        source = node_by_id.get(edge.get("from"))
        target = node_by_id.get(edge.get("to"))
        if not source or not target:
            continue
        source_lane, target_lane = source.get("lane"), target.get("lane")
        if source_lane == target_lane:
            continue
        backward = isinstance(source_lane, int) and isinstance(target_lane, int) and target_lane < source_lane
        cross_lane_edges.append(
            {
                "from": edge.get("from"),
                "to": edge.get("to"),
                "from_lane": lane_names.get(source_lane),
                "to_lane": lane_names.get(target_lane),
                "backward": backward,
            }
        )
    if any(item["backward"] for item in cross_lane_edges):
        warnings.append("存在跨泳道回退连线")
    empty_lanes = [
        name
        for index, name in lane_names.items()
        if not any(isinstance(node, dict) and node.get("lane") == index for node in nodes)
    ]
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "cross_lane_edges": cross_lane_edges,
        "empty_lanes": empty_lanes,
    }


def _check_links(flow, root):
    if isinstance(flow, dict) and isinstance(flow.get("pages"), list):
        flow = flow["pages"][0] if flow["pages"] else {}
    result = _validate_flow(flow)
    errors = list(result["errors"])
    warnings = list(result["warnings"])
    edges = flow.get("edges", []) if isinstance(flow, dict) else []
    seen = set()
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        pair = (edge.get("from"), edge.get("to"))
        if pair in seen:
            warnings.append(f"重复连线：{pair[0]} -> {pair[1]}")
        seen.add(pair)
    unglued = []
    if root is not None:
        connect_map = {}
        for connect in root.findall("./{*}Connects/{*}Connect"):
            connect_map.setdefault(connect.get("FromSheet"), set()).add(connect.get("FromCell"))
        for shape in root.findall("./{*}Shapes/{*}Shape"):
            name = shape.get("NameU", "")
            if not name.startswith("Dynamic connector"):
                continue
            shape_id = shape.get("ID")
            cells = connect_map.get(shape_id, set())
            missing = [cell for cell in ("BeginX", "EndX") if cell not in cells]
            if missing:
                text = "".join("".join(item.itertext()) for item in shape.findall("./{*}Text"))[:60]
                unglued.append({"id": shape_id, "missing": missing, "text": text})
    if unglued:
        warnings.append("存在未完全吸附的动态连接线")
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "unglued_connectors": unglued,
    }


def _shape_cell(shape, name):
    cell = next((item for item in shape.findall("./{*}Cell") if item.get("N") == name), None)
    if cell is None or cell.get("V") is None:
        return 0.0
    try:
        return float(cell.get("V"))
    except (TypeError, ValueError):
        return 0.0


def _is_node_shape(name):
    return name == "PrismBox" or name.startswith(("Process", "Decision", "Start/End"))


def _check_overlap(flow, shapes, pages):
    if isinstance(flow.get("pages"), list):
        flow = flow["pages"][0] if flow["pages"] else {}
    width_cell = pages.find(".//{*}Cell[@N='PageWidth']")
    height_cell = pages.find(".//{*}Cell[@N='PageHeight']")
    page_width = float(width_cell.get("V")) if width_cell is not None else 0.0
    page_height = float(height_cell.get("V")) if height_cell is not None else 0.0
    nodes = []
    for shape in shapes:
        name = shape.get("NameU", "")
        if not _is_node_shape(name):
            continue
        width, height = _shape_cell(shape, "Width"), _shape_cell(shape, "Height")
        pinx, piny = _shape_cell(shape, "PinX"), _shape_cell(shape, "PinY")
        text = "".join("".join(item.itertext()) for item in shape.findall("./{*}Text"))[:120]
        nodes.append(
            {
                "name": name,
                "text": text,
                "left": pinx - width / 2,
                "right": pinx + width / 2,
                "bottom": piny - height / 2,
                "top": piny + height / 2,
            }
        )
    errors, warnings = [], []
    flow_nodes = flow.get("nodes") or []
    if len(nodes) != len(flow_nodes):
        warnings.append(f"VSDX 节点数 {len(nodes)} 与结构化 flow 节点数 {len(flow_nodes)} 不一致")
    for index, node in enumerate(nodes):
        node_id = flow_nodes[index].get("id") if index < len(flow_nodes) else node["text"] or f"#{index + 1}"
        if not node["text"]:
            warnings.append(f"节点 {node_id} 没有文字")
        if (
            node["left"] < -0.02
            or node["bottom"] < -0.02
            or node["right"] > page_width + 0.02
            or node["top"] > page_height + 0.02
        ):
            errors.append(f"节点 {node_id} 超出页面边界")
    for left_index, left in enumerate(nodes):
        for right_index in range(left_index + 1, len(nodes)):
            right = nodes[right_index]
            overlap_x = min(left["right"], right["right"]) - max(left["left"], right["left"])
            overlap_y = min(left["top"], right["top"]) - max(left["bottom"], right["bottom"])
            if overlap_x > 0.02 and overlap_y > 0.02:
                left_id = flow_nodes[left_index].get("id") if left_index < len(flow_nodes) else left["text"]
                right_id = flow_nodes[right_index].get("id") if right_index < len(flow_nodes) else right["text"]
                errors.append(f"节点 {left_id} 与 {right_id} 重叠")
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "nodes": len(nodes),
        "page": {"width": page_width, "height": page_height},
    }


def _flow_positions(flow):
    lanes = flow["lanes"]
    nodes = flow["nodes"]
    lane_nodes = [[] for _ in lanes]
    for node in nodes:
        lane_nodes[node["lane"] - 1].append(node)
    max_rows = max(1, max((len(items) for items in lane_nodes), default=0))
    lane_width = 3.5
    width = len(lanes) * lane_width
    height = max_rows * 1.5 + 1.8
    positions = {
        node["id"]: ((lane_index + 0.5) * lane_width, height - 1.5 - row * 1.5)
        for lane_index, items in enumerate(lane_nodes)
        for row, node in enumerate(items)
    }
    return lane_nodes, positions, lane_width, width, height


def _mermaid_label(text):
    return str(text or "").replace('"', "&quot;").replace("\n", "<br/>").replace("|", "&#124;")


def _mermaid_page(flow):
    nodes = flow.get("nodes") or []
    lanes = flow.get("lanes") or ["默认"]
    mapping = {node.get("id"): f"n{index}" for index, node in enumerate(nodes)}
    lines = ["flowchart TD"]
    placed = set()
    for lane_index, lane in enumerate(lanes, 1):
        lines.append(f'  subgraph L{lane_index}["{_mermaid_label(lane)}"]')
        for node in nodes:
            if node.get("lane") != lane_index:
                continue
            node_id = mapping.get(node.get("id"))
            kind = node.get("kind", "task")
            label = _mermaid_label(node.get("text"))
            if kind == "decision":
                lines.append(f'    {node_id}{{"{label}"}}')
            elif kind in {"start", "end"}:
                lines.append(f'    {node_id}(["{label}"])')
            else:
                lines.append(f'    {node_id}["{label}"]')
            placed.add(node.get("id"))
        lines.append("  end")
    for node in nodes:
        if node.get("id") in placed:
            continue
        node_id = mapping.get(node.get("id"))
        kind = node.get("kind", "task")
        label = _mermaid_label(node.get("text"))
        if kind == "decision":
            lines.append(f'  {node_id}{{"{label}"}}')
        elif kind in {"start", "end"}:
            lines.append(f'  {node_id}(["{label}"])')
        else:
            lines.append(f'  {node_id}["{label}"]')
    for edge in flow.get("edges", []):
        source = mapping.get(edge.get("from"))
        target = mapping.get(edge.get("to"))
        if not source or not target:
            continue
        label = str(edge.get("label") or "").strip()
        if label:
            lines.append(f"  {source} -->|{_mermaid_label(label)}| {target}")
        else:
            lines.append(f"  {source} --> {target}")
    return "\n".join(lines)


def _mermaid_flow(flow):
    if isinstance(flow, dict) and isinstance(flow.get("pages"), list):
        sections = []
        for index, page in enumerate(flow["pages"], 1):
            title = page.get("title") or f"Page {index}"
            sections.append(f"%% Page {index}: {title}\n{_mermaid_page(page)}")
        return "\n\n".join(sections)
    return _mermaid_page(flow)


def _svg_flow(flow):
    result = _validate_flow(flow)
    if not result["valid"]:
        raise ValueError
    _, positions, lane_width, width, height = _flow_positions(flow)
    scale = 96
    doc = _svg(width * scale, height * scale)
    title = ET.Element("title")
    title.text = str(flow.get("title") or "流程图")
    doc.insert(0, title)
    ET.SubElement(doc, "desc").text = "由 Prism Visio 生成器创建的结构化泳道流程图"
    for lane_index, lane in enumerate(flow["lanes"]):
        x = lane_index * lane_width * scale
        lane_shape = _shape(
            doc,
            "rect",
            x=x,
            y=0,
            width=lane_width * scale,
            height=height * scale,
            fill="#F7FAFC" if lane_index % 2 == 0 else "#EDF5FB",
            stroke="#D6E0EC",
        )
        _svg_title(lane_shape, f"泳道：{lane}")
        _shape(
            doc,
            "rect",
            x=x + 0.2 * scale,
            y=0.15 * scale,
            width=(lane_width - 0.4) * scale,
            height=0.45 * scale,
            fill="#E8F0FA",
            stroke="#B9C8DA",
        )
        _shape(
            doc,
            "text",
            x=x + lane_width * scale / 2,
            y=0.45 * scale,
            text_anchor="middle",
            dominant_baseline="middle",
            font_size=15,
            fill="#12304b",
        ).text = lane
    edge_points = []
    for edge in flow.get("edges", []):
        x, y = positions[edge["from"]]
        u, v = positions[edge["to"]]
        dx, dy = u - x, v - y
        length = max(abs(dx) / 1.35, abs(dy) / 0.4)
        if length <= 0:
            continue
        start = ((x + dx / length) * scale, (height - (y + dy / length)) * scale)
        end = ((u - dx / length) * scale, (height - (v - dy / length)) * scale)
        edge_points.append((edge, start, end))
        line = _shape(
            doc,
            "line",
            x1=start[0],
            y1=start[1],
            x2=end[0],
            y2=end[1],
            stroke="#275578",
            stroke_width=1.5,
            marker_end="url(#arrow)",
        )
        _svg_title(line, edge.get("alt") or edge.get("label") or f"{edge['from']} 到 {edge['to']}")
    for node in flow["nodes"]:
        x, y = positions[node["id"]]
        kind = node.get("kind", "task")
        cx, cy = x * scale, (height - y) * scale
        if kind == "decision":
            points = " ".join(
                f"{px * scale},{(height - py) * scale}"
                for px, py in (
                    (x - 1.35, y),
                    (x, y + 0.4),
                    (x + 1.35, y),
                    (x, y - 0.4),
                )
            )
            node_shape = _shape(
                doc, "polygon", points=points, fill=_FLOW_FILL[kind], stroke="#275578", stroke_width=1.5
            )
        else:
            node_shape = _shape(
                doc,
                "rect",
                x=(x - 1.35) * scale,
                y=(height - (y + 0.4)) * scale,
                width=2.7 * scale,
                height=0.8 * scale,
                fill=_FLOW_FILL[kind],
                stroke="#275578",
                stroke_width=1.5,
            )
        _svg_title(node_shape, node.get("alt") or node["text"])
        _shape(
            doc,
            "text",
            x=cx,
            y=cy,
            text_anchor="middle",
            dominant_baseline="middle",
            font_size=14 if kind != "decision" else 12,
            fill="#12304b",
        ).text = node["text"]
    for edge, start, end in edge_points:
        label = str(edge.get("label") or "").strip()
        if not label:
            continue
        label_shape = _shape(
            doc,
            "text",
            x=(start[0] + end[0]) / 2,
            y=(start[1] + end[1]) / 2,
            text_anchor="middle",
            dominant_baseline="middle",
            font_size=12,
            fill="#275578",
            paint_order="stroke",
            stroke="#ffffff",
            stroke_width=3,
        )
        _svg_title(label_shape, edge.get("alt") or label)
        label_shape.text = label
    return "svg", _xml(doc)


def visio(op, a, data):
    if op == "create":
        return _vsdx(a["steps"], [(i, i + 1) for i in range(1, len(a["steps"]))], 1)
    if op == "create_flow":
        return _vsdx_flow(a["flow"])
    with ZipFile(io.BytesIO(data[0])) as z:
        local_zip._entries(z)
        root = fromstring(z.read("visio/pages/page1.xml"))
        shapes = root.findall("./{*}Shapes/{*}Shape")
        records = [
            {
                "id": s.get("ID"),
                "name": s.get("NameU", ""),
                "text": "".join("".join(t.itertext()) for t in s.findall("./{*}Text"))[:256],
            }
            for s in shapes[:500]
        ]
        if op == "read":
            return {"shapes": records, "total": len(shapes)}
        flow = json.loads(z.read("prism/flow.json")) if "prism/flow.json" in z.namelist() else None
        pages = fromstring(z.read("visio/pages/pages.xml"))
        cols = int(float(pages.find(".//{*}Cell[@N='PageWidth']").get("V")) / 3.5)
        if op == "flow_read":
            return flow if isinstance(flow, dict) else _flow_from_records(records, cols)
        if op == "flow_validate":
            if isinstance(flow, dict) and isinstance(flow.get("pages"), list):
                results = [
                    {"page": index, **_validate_flow(page)}
                    for index, page in enumerate(flow["pages"], 1)
                ]
                return {"valid": all(item["valid"] for item in results), "pages": results}
            return _validate_flow(flow if isinstance(flow, dict) else _flow_from_records(records, cols))
        if op == "check_overlap":
            effective = flow if isinstance(flow, dict) else _flow_from_records(records, cols)
            return _check_overlap(effective, shapes, pages)
        if op == "check_flow":
            effective = flow if isinstance(flow, dict) else _flow_from_records(records, cols)
            return _check_flow(effective)
        if op == "check_lanes":
            effective = flow if isinstance(flow, dict) else _flow_from_records(records, cols)
            return _check_lanes(effective)
        if op == "check_links":
            effective = flow if isinstance(flow, dict) else _flow_from_records(records, cols)
            return _check_links(effective, root)
        if op == "export_json":
            effective = flow if isinstance(flow, dict) else _flow_from_records(records, cols)
            return "json", json.dumps(effective, ensure_ascii=False, indent=2).encode("utf-8")
        if op == "export_mermaid":
            effective = flow if isinstance(flow, dict) else _flow_from_records(records, cols)
            return "mmd", _mermaid_flow(effective).encode("utf-8")
        if op == "export_svg":
            effective = flow if isinstance(flow, dict) else _flow_from_records(records, cols)
            page_number = a.get("page", 1)
            if isinstance(effective, dict) and isinstance(effective.get("pages"), list):
                if (
                    not isinstance(page_number, int)
                    or not 1 <= page_number <= len(effective["pages"])
                ):
                    raise ValueError
                effective = effective["pages"][page_number - 1]
            elif page_number != 1:
                raise ValueError
            return _svg_flow(effective)
        if op == "export" and isinstance(flow, dict):
            if isinstance(flow.get("pages"), list):
                flow = flow["pages"][0] if flow["pages"] else None
            if isinstance(flow, dict):
                return _svg_flow(flow)
        if flow is not None and op in {"add_shape", "connect", "layout"}:
            raise ValueError
        if len(shapes) > 500:
            raise ValueError
    nodes = []
    edges = []
    if not 1 <= cols <= 12:
        raise ValueError
    for s in records:
        if s["name"] == "PrismBox":
            nodes.append(s["text"])
        elif re.fullmatch(r"PrismEdge_\d+_\d+", s["name"]):
            edges.append([int(x) for x in s["name"].split("_")[1:]])
        elif s["name"] not in {"PrismLane", "PrismLaneLabel", "PrismEdgeLabel"}:
            raise ValueError
    if op == "add_shape":
        nodes.append(a["title"])
    elif op == "connect":
        edges.append((a["source"], a["target"]))
    elif op == "layout":
        cols = math.ceil(math.sqrt(len(nodes)))
        cols = min(cols, 3)
    elif op == "export":
        return _graph("visio", nodes, edges, [(i % cols, i // cols) for i in range(len(nodes))])
    return _vsdx(nodes, edges, cols)
