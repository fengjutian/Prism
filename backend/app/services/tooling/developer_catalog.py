"""Registry shared by browser, git, database and local development adapters."""

from prism_tools.developer_catalog import BROWSER as BROWSER
from prism_tools.developer_catalog import GIT as GIT
from prism_tools.developer_catalog import LOCAL as LOCAL
from prism_tools.developer_catalog import SQL as SQL
from prism_tools.developer_catalog import WINDOWS as WINDOWS


def number(lo, hi):
    return {"type": "integer", "minimum": lo, "maximum": hi}


TEXT = {"type": "string", "minLength": 1, "maxLength": 128}
FIELDS = {
    "class_name": TEXT,
    "side": {"type": "string", "enum": ["left", "right"]},
    "x2": number(0, 16000),
    "y2": number(0, 16000),
    "dpi": number(48, 768),
    "rects": {
        "type": "array",
        "items": {"type": "array", "minItems": 4, "maxItems": 4, "items": number(-65536, 65536)},
        "minItems": 1,
        "maxItems": 64,
    },
    "lines": number(1, 500),
    "module": TEXT,
    "needle": TEXT,
}


def constrain(name, props):
    if "paths" in props:
        many = name in {"code.module_graph", "code.duplicates", "code.cycles", "code.impact"}
        props["paths"] = {**props["paths"], "minItems": 2, "maxItems": 32 if many else 2}
    if name in WINDOWS:
        props["binding"] = {**TEXT, "description": "PRISM_BOUND_WINDOW: agent_id:pid:start_ms:hwnd"}
        for k in ("x", "y"):
            if k in props:
                props[k] = number(-32000, 32000)
        if "width" in props:
            props.update(width=number(160, 4096), height=number(120, 4096))
