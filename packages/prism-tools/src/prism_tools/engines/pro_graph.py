"""Static SVG diagrams and a small, round-trippable Visio subset."""

import io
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
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:
        ct = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
        ET.SubElement(
            ct, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml"
        )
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
    return "vsdx", buf.getvalue()


def visio(op, a, data):
    if op == "create":
        return _vsdx(a["steps"], [(i, i + 1) for i in range(1, len(a["steps"]))], 1)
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
            for s in shapes[:200]
        ]
        if op == "read":
            return {"shapes": records, "total": len(shapes)}
        if len(shapes) > 90:
            raise ValueError
        pages = fromstring(z.read("visio/pages/pages.xml"))
        cols = int(float(pages.find(".//{*}Cell[@N='PageWidth']").get("V")) / 3.5)
    nodes = []
    edges = []
    if cols not in (1, 2, 3):
        raise ValueError
    for s in records:
        if s["name"] == "PrismBox":
            nodes.append(s["text"])
        elif re.fullmatch(r"PrismEdge_\d+_\d+", s["name"]):
            edges.append([int(x) for x in s["name"].split("_")[1:]])
        else:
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
