"""Local productivity tool definitions."""

from prism_tools.pro_catalog import TOOLS as TOOLS

from app.services.tooling.office.advanced.advanced_catalog import FIELDS as COMMON
from app.services.tooling.office.advanced.advanced_catalog import _items, _number, _str


def _int(lo=1, hi=100):
    return _number(lo, hi, "integer")


_DATA = {"type": "object", "additionalProperties": True, "maxProperties": 50}
_COLOR = {"type": "string", "pattern": "^#[a-fA-F0-9]{6}$"}
_OPTIONAL_COLOR = {"type": "string", "pattern": "^(#[a-fA-F0-9]{6})?$"}
_NODE_STYLE = {
    "type": "object",
    "properties": {
        "fill": _COLOR,
        "line": _COLOR,
        "line_width": _number(0, 20),
        "text_color": _COLOR,
        "font_size": _number(6, 72),
        "bold": {"type": "boolean"},
    },
    "additionalProperties": False,
}
_EDGE_STYLE = {
    "type": "object",
    "properties": {
        "color": _COLOR,
        "line_width": _number(0, 20),
        "dash": {"type": "string", "enum": ["solid", "dash", "dot", "dashDot"]},
        "arrow": {"type": "string", "enum": ["end", "both", "none"]},
        "label_position": {"type": "string", "enum": ["middle", "above", "below"]},
    },
    "additionalProperties": False,
}
_ALT_ITEM = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": ["node", "edge", "lane"]},
        "id": _str(40, 0),
        "from": _str(40, 0),
        "to": _str(40, 0),
        "index": _int(1, 12),
        "alt": _str(240, 0),
    },
    "required": ["type", "alt"],
    "additionalProperties": False,
}
_ANNOTATION = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "enum": ["node", "edge", "lane", "page"]},
        "id": _str(40, 0),
        "from": _str(40, 0),
        "to": _str(40, 0),
        "index": _int(1, 12),
        "page": _int(1, 500),
        "text": _str(1000),
    },
    "required": ["target", "text"],
    "additionalProperties": False,
}
_LINK = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "enum": ["node", "edge", "lane", "page"]},
        "id": _str(40, 0),
        "from": _str(40, 0),
        "to": _str(40, 0),
        "index": _int(1, 12),
        "page": _int(1, 500),
        "url": _str(512),
        "subaddress": _str(240, 0),
        "label": _str(240, 0),
    },
    "required": ["target", "url"],
    "additionalProperties": False,
}
_TARGET = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "enum": ["node", "edge", "lane"]},
        "id": _str(40, 0),
        "from": _str(40, 0),
        "to": _str(40, 0),
        "index": _int(1, 12),
    },
    "required": ["target"],
    "additionalProperties": False,
}
_WAYPOINT = {
    "type": "object",
    "properties": {"x": _number(0, 100), "y": _number(0, 100)},
    "required": ["x", "y"],
    "additionalProperties": False,
}
_EDGE_WAYPOINTS = {
    "type": "object",
    "properties": {
        "from": _str(40),
        "to": _str(40),
        "points": _items(_WAYPOINT, 0, 20),
    },
    "required": ["from", "to", "points"],
    "additionalProperties": False,
}
_FLOW_NODE = {
    "type": "object",
    "properties": {
        "id": _str(40),
        "text": _str(240),
        "lane": _int(1, 12),
        "kind": {"type": "string", "enum": ["start", "end", "task", "decision"]},
        "alt": _str(240, 0),
        "data": _DATA,
        "style": _NODE_STYLE,
        "x": _number(0, 100),
        "y": _number(0, 100),
    },
    "required": ["id", "text", "lane"],
    "additionalProperties": False,
}
_FLOW_EDGE = {
    "type": "object",
    "properties": {
        "from": _str(40),
        "to": _str(40),
        "label": _str(120, 0),
        "alt": _str(240, 0),
        "style": _EDGE_STYLE,
        "waypoints": _items(_WAYPOINT, 0, 20),
    },
    "required": ["from", "to"],
    "additionalProperties": False,
}
_FLOW = {
    "type": "object",
    "properties": {
        "title": _str(120, 0),
        "lanes": {**_items(_str(60), 1, 12), "uniqueItems": True},
        "lane_alt": _items(_str(240, 0), 0, 12),
        "nodes": _items(_FLOW_NODE, 1, 80),
        "edges": _items(_FLOW_EDGE, 0, 160),
        "comments": _items(_ANNOTATION, 0, 100),
        "links": _items(_LINK, 0, 100),
    },
    "required": ["lanes", "nodes"],
    "additionalProperties": False,
}
_FLOW_NODE_UPDATE = {
    "type": "object",
    "properties": {
        "id": _str(40),
        "text": _str(240, 0),
        "lane": _int(1, 12),
        "kind": {"type": "string", "enum": ["start", "end", "task", "decision"]},
        "alt": _str(240, 0),
        "data": _DATA,
        "style": _NODE_STYLE,
        "x": _number(0, 100),
        "y": _number(0, 100),
    },
    "required": ["id"],
    "additionalProperties": False,
}
_FLOW_EDGE_UPDATE = {
    "type": "object",
    "properties": {
        "from": _str(40),
        "to": _str(40),
        "label": _str(120, 0),
        "alt": _str(240, 0),
        "style": _EDGE_STYLE,
        "waypoints": _items(_WAYPOINT, 0, 20),
    },
    "required": ["from", "to"],
    "additionalProperties": False,
}
_FLOW_EDGE_REFERENCE = {
    "type": "object",
    "properties": {"from": _str(40), "to": _str(40)},
    "required": ["from", "to"],
    "additionalProperties": False,
}
_FLOW_PATCH = {
    "type": "object",
    "properties": {
        "title": _str(120, 0),
        "lanes": {**_items(_str(60), 1, 12), "uniqueItems": True},
        "nodes_add": _items(_FLOW_NODE, 0, 80),
        "nodes_update": _items(_FLOW_NODE_UPDATE, 0, 80),
        "nodes_remove": _items(_str(40), 0, 80),
        "edges_add": _items(_FLOW_EDGE, 0, 160),
        "edges_update": _items(_FLOW_EDGE_UPDATE, 0, 160),
        "edges_remove": _items(_FLOW_EDGE_REFERENCE, 0, 160),
    },
    "additionalProperties": False,
}


FIELDS = {
    "report_type": {"type": "string", "enum": ["official", "technical", "bid", "contract", "research"]},
    "chapter_number": _int(1, 500),
    "chapter_title": _str(200),
    "chapter_body": _str(50000),
    "baseline": _str(512),
    "threshold": _int(0, 16777216),
    "prefix": _str(64),
    "labels": _items(_str(100), 1, 100),
    "family": _str(64),
    "points": _int(6, 96),
    "records": _items(COMMON["replacements"], 1, 20),
    "margin": _int(1, 60),
    "index": _int(),
    "metric": _int(1, 1024),
    "other": _str(31),
    "cutoff": _number(-1e15, 1e15),
    "color": {"type": "string", "pattern": "^#[a-fA-F0-9]{6}$"},
    "amounts": _items(_number(-1e12, 1e12), 1, 100),
    "source": _int(),
    "target": _int(),
    "nodes": _items(_str(40), 1, 24),
    "edges": _items(_items(_int(1, 24), 2, 2), 0, 48),
    "tasks": _items(
        {
            "type": "object",
            "properties": {"label": _str(60), "start": _int(0, 365), "duration": _int(1, 365)},
            "required": ["label", "start", "duration"],
            "additionalProperties": False,
        }
    ),
    "confidence": _number(0, 1),
    "tolerance": _int(0, 255),
    "radius": _int(1, 30),
    "flow": _FLOW,
    "flow_pages": _items(_FLOW, 1, 12),
    "patch": _FLOW_PATCH,
    "order": {**_items(_int(1, 500), 1, 100), "uniqueItems": True},
    "node": _str(40),
    "lane_name": _str(60),
    "page_name": _str(120),
    "dpi": _int(72, 600),
    "data": _DATA,
    "alt_items": _items(_ALT_ITEM, 1, 100),
    "annotations": _items(_ANNOTATION, 1, 100),
    "links": _items(_LINK, 1, 100),
    "node_style": _NODE_STYLE,
    "edge_style": _EDGE_STYLE,
    "position": {
        "type": "object",
        "properties": {"x": _number(0, 100), "y": _number(0, 100)},
        "required": ["x", "y"],
        "additionalProperties": False,
    },
    "align_axis": {
        "type": "string",
        "enum": ["left", "center", "right", "top", "middle", "bottom"],
    },
    "name": _str(120),
    "targets": _items(_TARGET, 1, 100),
    "stencil": _str(240),
    "master": _str(120),
    "template": _str(240),
    "to_page": _int(1, 500),
    "waypoints": _items(_EDGE_WAYPOINTS, 1, 100),
    "paper": {"type": "string", "enum": ["A3", "A4", "A5", "Letter", "Legal", "custom"]},
    "orientation": {"type": "string", "enum": ["portrait", "landscape"]},
    "page_width": _number(0, 100),
    "page_height": _number(0, 100),
    "page_margin": _number(0, 100),
    "background": _OPTIONAL_COLOR,
    "route_style": {"type": "string", "enum": ["orthogonal", "straight", "curved", "center"]},
    "theme": {"type": "string", "enum": ["default", "blue", "green", "warm", "dark"]},
    "legend_mode": {"type": "string", "enum": ["lanes", "kinds", "all"]},
    "edge": {
        "type": "object",
        "properties": {"from": _str(40), "to": _str(40)},
        "required": ["from", "to"],
        "additionalProperties": False,
    },
}


def constrain(name, props):
    if name in {"word.review_context", "word.edit_paragraph"}:
        props["index"] = _int(1, 1000000)
    if name == "word.edit_paragraph":
        props["old"] = _str(4000)
        props["new"] = _str(8000, 0)
    if name == "file.snapshot":
        props["files"] = {**props["files"], "maxItems": 199}
    if name == "file.sequence":
        props["prefix"] = {**props["prefix"], "pattern": r"^[^/\\]+$"}
    if name == "excel.pivot":
        for field, desc in (("column", "行分类列号"), ("metric", "列分类列号"), ("series", "求和数值列号")):
            props[field] = {**props[field], "description": desc}
    if name == "pdf.redact":
        props["old"] = {
            **props["old"],
            "description": "仅移除匹配的可搜索文字。请另行检查图片、隐藏信息和元数据。",
        }
    if name in ("excel.compare", "image.difference"):
        props["paths"] = _items(_str(512), 2, 2)
    elif "paths" in props:
        props["paths"] = _items(_str(512), 2, 8)
    if name == "image.print_sheet":
        props["column"] = _int(1, 4)
    if name.startswith("ocr.") or name == "pdf.searchable":
        props["path" if "path" in props else "paths"] = {
            **props.get("path", props.get("paths")),
            "description": "PDF" if name == "pdf.searchable" else "PNG/JPEG/WebP",
        }
