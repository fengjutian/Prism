"""Closed operation list and additional input constraints for local tools."""

from __future__ import annotations

from typing import Any

from prism_tools.advanced_catalog import TOOLS as TOOLS


def _str(n=128, low=1):
    return {"type": "string", "minLength": low, "maxLength": n}


def _number(low, high, kind="number"):
    return {"type": kind, "minimum": low, "maximum": high}


def _items(item, low=1, high=20):
    return {"type": "array", "minItems": low, "maxItems": high, "items": item}


def _enum(*values):
    return {"type": "string", "enum": list(values)}


_ENCODING = _enum("utf-8", "utf-8-sig", "gb18030", "utf-16")
FIELDS: dict[str, Any] = {
    "chunk_bytes": _number(1024, 16 * 1024**2, "integer"),
    "source_encoding": _ENCODING,
    "target_encoding": _ENCODING,
    "overlay": _str(512),
    "picture": _str(512),
    "header": _str(256, 0),
    "footer": _str(256, 0),
    "replacements": {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 50,
        "propertyNames": _str(),
        "additionalProperties": _str(1000, 0),
    },
    "series": _number(1, 1024, "integer"),
    "chart_type": _enum("bar", "line"),
    "choices": _items(_str(64)),
    "quality": _number(10, 95, "integer"),
    "axis": _enum("horizontal", "vertical"),
    "opacity": _number(0.05, 1),
    "brightness": _number(0.1, 3),
    "contrast": _number(0.1, 3),
    "speed": _number(0.5, 2),
    "gain_db": _number(-30, 12),
    "audio_format": _enum("wav", "mp3", "flac", "ogg"),
    "steps": _items(_str(80), 2, 24),
    "actors": {**_items(_str(40), 2, 8), "uniqueItems": True},
    "messages": _items(
        {
            "type": "object",
            "properties": {"sender": _str(40), "receiver": _str(40), "text": _str(100)},
            "required": ["sender", "receiver", "text"],
            "additionalProperties": False,
        },
        1,
        50,
    ),
    "recipient": _str(254),
    "subject": _str(256),
    "start": _str(48),
    "end": _str(48),
    "location": _str(512, 0),
}


def constrain(name, props):
    if name in {"file.text_diff", "word.compare"}:
        props["paths"] = _items(_str(512), 2, 2)
    elif "paths" in props:
        props["paths"] = _items(_str(512), 2, 8)
    if name == "image.contact_sheet":
        props["column"] = _number(1, 8, "integer")
        props["width"] = _number(32, 1024, "integer")
    if name == "ppt.table":
        props["rows"] = _items(
            _items({"type": ["string", "number", "boolean", "null"], "maxLength": 100}, 1, 8), 1, 14
        )
