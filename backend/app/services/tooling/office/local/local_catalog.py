"""Fixed local document operations. No client-controlled commands or output paths."""

from __future__ import annotations

import re
from typing import Any

from prism_tools import extensions
from prism_tools.local_catalog import ARCHIVES as ARCHIVES
from prism_tools.local_catalog import BASE_TOOLS as BASE_TOOLS
from prism_tools.local_catalog import DATA_TOOLS as DATA_TOOLS
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import ToolDefinition
from app.services.tooling import api_examples, developer_catalog, quality_catalog
from app.services.tooling.office.advanced import advanced_catalog
from app.services.tooling.office.deck import deck_pipeline, deck_studio
from app.services.tooling.office.pro import pro_catalog
from app.services.tooling.office.shared.document_inputs import document_schema

PASSWORD_PATTERN = r"^\{\{secret:[A-Za-z][A-Za-z0-9_.-]{0,119}\}\}$"


def normalize_notes(name, args):
    """Canonicalize before registry lookup, policy evaluation and audit."""
    if name == "ppt_notes" and "notes" not in args and "text" not in args:
        return "ppt.notes", args
    if "notes" in args and ("text" not in args or args["text"] == args["notes"]):
        args = dict(args)
        args["text"] = args.pop("notes")
    return "ppt.set_notes", args


def archive_arguments(name, args):
    """Keep invalid plaintext credentials out of invocation and approval records."""
    if name not in ARCHIVES:
        return args
    allowed = ARCHIVES[name][1].split()
    if not set(args).issubset(allowed):
        return {"invalid_argument": True}
    if "password_ref" in args and not re.fullmatch(PASSWORD_PATTERN, str(args["password_ref"])):
        return {"invalid_password_ref": True}
    for key, value in args.items():
        if key != "password_ref" and "{{secret:" in str(value):
            return {"invalid_argument": True}
    return args


EXTENSIONS = {
    name: (description, keys, name not in extensions.ARTIFACTS)
    for name, (description, keys) in extensions.TOOLS.items()
}
TOOLS = {
    **advanced_catalog.TOOLS,
    **pro_catalog.TOOLS,
    **developer_catalog.LOCAL,
    **api_examples.TOOLS,
    **quality_catalog.TOOLS,
    **BASE_TOOLS,
    **EXTENSIONS,
    **deck_pipeline.TOOLS,
    **deck_studio.TOOLS,
}
READ = {name for name, (_, _, read) in TOOLS.items() if read}


def _string(size: int, minimum: int = 1) -> dict:
    return {"type": "string", "minLength": minimum, "maxLength": size}


def _int(size: int, minimum: int = 1) -> dict:
    return {"type": "integer", "minimum": minimum, "maximum": size}


def _list(items: dict, size: int) -> dict:
    return {"type": "array", "minItems": 1, "maxItems": size, "items": items}


def _object(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


FIELDS: dict[str, Any] = {
    **advanced_catalog.FIELDS,
    **pro_catalog.FIELDS,
    **developer_catalog.FIELDS,
    **api_examples.FIELDS,
    **quality_catalog.FIELDS,
    "output": {"type": "string", "enum": ["csv", "tsv", "json", "jsonl", "xlsx"]},
    "columns": {**_list(_string(128), 100), "uniqueItems": True},
    "field": _string(128),
    "value": {"type": ["string", "number", "boolean", "null"], "maxLength": 32000},
    "descending": {"type": "boolean"},
    "password_ref": {"type": "string", "pattern": PASSWORD_PATTERN, "description": "{{secret:ARCHIVE_PASSWORD}}"},
    "compression": {"type": "string", "enum": ["none", "gzip"]},
    "files": {**_list(_string(400), 200), "uniqueItems": True},
    "members": {**_list(_string(400), 200), "uniqueItems": True},
    "member": _string(400),
    "path": _string(512),
    "paths": _list(_string(512), 8),
    "query": _string(100),
    "key": _string(128),
    "degrees": {"type": "number", "minimum": -45, "maximum": 45},
    "manifest": {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 200,
        "additionalProperties": _string(400),
    },
    "page": _int(500),
    "pages": _list(_int(500), 100),
    "angle": {"type": "integer", "enum": [90, 180, 270]},
    "title": _string(256),
    "text": _string(16000),
    "old": _string(256),
    "new": _string(512, 0),
    "sheet": _string(31),
    "row": _int(100000),
    "column": _int(1024),
    "rows": _list(_list({"type": ["string", "number", "boolean", "null"], "maxLength": 512}, 50), 200),
    "slides": _list(_object({"title": _string(256), "text": _string(2000, 0)}), 30),
    "width": _int(4096),
    "height": _int(4096),
    "x": _int(16000, 0),
    "y": _int(16000, 0),
    "format": {"type": "string", "enum": ["png", "jpeg", "webp"]},
    "seconds": {"type": "number", "minimum": 0, "maximum": 86400},
    "duration": {"type": "number", "minimum": 0.1, "maximum": 30},
}


def register(db: Session) -> None:
    catalog = {**TOOLS, **developer_catalog.WINDOWS}
    query = select(ToolDefinition).where(ToolDefinition.name.in_(catalog))
    existing = {row.name: row for row in db.scalars(query)}
    for name, (desc, keys, read) in catalog.items():
        if name in existing:
            row = existing[name]
            if row.execution_type == "builtin" and row.input_schema:
                updated = document_schema(name, row.input_schema)
                if updated != row.input_schema:
                    row.input_schema = updated
            continue
        props = {k: FIELDS[k] for k in keys.split()}
        native = name in developer_catalog.WINDOWS
        if native or name in developer_catalog.LOCAL:
            developer_catalog.constrain(name, props)
        if name in pro_catalog.TOOLS:
            pro_catalog.constrain(name, props)
        if name in advanced_catalog.TOOLS:
            advanced_catalog.constrain(name, props)
        if name == "file.compare":
            props["paths"] = {**props["paths"], "minItems": 2, "maxItems": 2}
        if name == "data.merge":
            props["paths"] = {**props["paths"], "minItems": 2, "uniqueItems": True}
        if name.startswith("data."):
            desc += "。输入 UTF-8 CSV、TSV、JSON 对象数组或 JSONL"
        if name == "excel.read":
            props.update(width=_int(50), height=_int(200))
        if name == "video.resize":
            props.update(width=_int(1920, 16))
        schema = _object(props)
        if name == "ocr.binarize":
            props["threshold"] = {"type": "integer", "minimum": 0, "maximum": 255}
        if name in {"data.pivot", "data.quantiles"}:
            props["column"] = _string(1024)
        if name == "data.pivot":
            props["row"] = _string(1024)
        if name in {"file.group_extensions", "knowledge.index", "knowledge.search", "knowledge.similar"}:
            props["paths"] = {**_list(_string(512), 200), "uniqueItems": True}
        if name == "data.join":
            props["paths"] = {**_list(_string(512), 2), "minItems": 2, "uniqueItems": True}
        if name in quality_catalog.TOOLS:
            quality_catalog.constrain(name, props)
        if name in {"api.request", "api.assert_response"}:
            props.update(api_examples.EXTRA)
        if name in ARCHIVES:
            if name != "zip_aes.create":
                schema["required"].remove("password_ref")
            for field in ("files", "members"):
                if field in props:
                    props[field] = {**props[field], "maxItems": 50}
            if "members" in props:
                schema["required"].remove("members")
            desc += "。密码仅通过 password_ref 引用已绑定凭据"
        if name in {"zip.extract", "tar.extract"}:
            schema["required"] = ["path"]
            props["members"] = {**props["members"], "maxItems": 50}
        db.add(
            ToolDefinition(
                name=name,
                description=desc
                + (
                    "。仅限本 Agent 的临时 Mock 服务。"
                    if name in api_examples.LIVE
                    else "。仅限管理员绑定的 Windows 窗口，需审批。"
                    if native
                    else "。只读授权目录。"
                    if read
                    else "。生成新产物，保留原文件。"
                ),
                execution_type="builtin",
                enabled=True,
                read_only=read,
                requires_approval=native or name == "ppt.save_design",
                input_schema=document_schema(name, schema),
                timeout_seconds=90,
            )
        )
    db.flush()
