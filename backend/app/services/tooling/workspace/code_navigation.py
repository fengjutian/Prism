"""Read-only syntax navigation. Parse only files fetched through the directory grant."""

from __future__ import annotations

from functools import partial
from pathlib import PurePath

import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_file

SYMBOLS = "code.symbols"
DEFINITION = "code.definition"
REFERENCES = "code.references"
SYNTAX = "code.syntax_check"
DESCRIPTIONS = {
    SYMBOLS: "列出授权目录中指定 Python、JS、TS、JSX、TSX 文件的主要符号、限定名和行号。可先用 local_directory.glob 选文件。",
    DEFINITION: "在指定源码文件中按名称或限定名查找定义，例如 Store.load。返回所有同名候选。",
    REFERENCES: "查找指定源码文件中的标识符引用候选。symbol 用裸名，scope 可指定所在作用域。未做跨文件语义解析。",
    SYNTAX: "静态检查指定 Python、JS、TS、JSX、TSX 文件的语法错误位置，不执行项目代码或类型检查。",
}
_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_LANGUAGES = {
    ".py": Language(tree_sitter_python.language()),
    ".js": _JS,
    ".jsx": _JS,
    ".mjs": _JS,
    ".cjs": _JS,
    ".ts": _TS,
    ".mts": _TS,
    ".cts": _TS,
    ".tsx": Language(tree_sitter_typescript.language_tsx()),
}
_DECLARATIONS = {
    "function_definition": "function",
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "function_signature": "function",
    "class_definition": "class",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "method_definition": "method",
    "method_signature": "method",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
    "variable_declarator": "variable",
    "assignment": "variable",
    "public_field_definition": "field",
    "field_definition": "field",
    "property_signature": "field",
}
_IDENTIFIERS = {"identifier", "type_identifier", "property_identifier", "shorthand_property_identifier"}
_CALLABLE = {"arrow_function", "function_expression", "lambda"}


def schema(name: str) -> dict:
    props = {
        "paths": {
            "type": "array",
            "minItems": 1,
            "maxItems": 32,
            "uniqueItems": True,
            "items": {"type": "string", "minLength": 1, "maxLength": 1024},
        },
        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
    }
    required = ["paths"]
    if name in {DEFINITION, REFERENCES}:
        props["symbol"] = {"type": "string", "minLength": 1, "maxLength": 256}
        required.append("symbol")
    if name == REFERENCES:
        props["scope"] = {"type": "string", "minLength": 1, "maxLength": 512}
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def _label(node: Node) -> str:
    return node.text[:256].decode("utf8", errors="ignore") if node.text else ""


def _location(node: Node) -> dict:
    row, column = node.start_point
    return {"line": row + 1, "column": column + 1}


def _parameter(node: Node) -> bool:
    parent = node.parent
    if not parent:
        return False
    if parent.type in {
        "parameters",
        "formal_parameters",
        "typed_parameter",
        "list_splat_pattern",
        "dictionary_splat_pattern",
    }:
        return True
    return any(
        parent.child_by_field_name(key) == node for key in ("parameter", "pattern", "name")
    ) and parent.type in {
        "required_parameter",
        "optional_parameter",
        "default_parameter",
        "typed_default_parameter",
        "arrow_function",
    }


def _receiver(node: Node) -> str | None:
    parent = node.parent
    if (
        parent
        and parent.type in {"member_expression", "attribute"}
        and parent.child_by_field_name("object") != node
    ):
        obj = parent.child_by_field_name("object")
        if obj and obj.type in {"identifier", "this", "super"}:
            return _label(obj)
    return None


def _rows(root: Node, tool: str, args: dict):
    # Use an explicit stack even for deeply nested generated code.
    stack = [(root, "")]
    while stack:
        node, scope = stack.pop()
        if tool == SYNTAX:
            if node.is_missing or node.is_error:
                yield {"kind": "missing" if node.is_missing else "error", "node": node.type, **_location(node)}
            if node.has_error:
                stack.extend((child, scope) for child in reversed(node.children) if child.has_error)
            continue
        kind = _DECLARATIONS.get(node.type)
        decl = None
        if kind:
            decl = node.child_by_field_name("left" if node.type == "assignment" else "name")
            if node.type == "field_definition":
                decl = node.child_by_field_name("property")
            if decl and decl.type in _IDENTIFIERS:
                label = _label(decl)
                qualified = f"{scope}.{label}" if scope else label
                value = node.child_by_field_name("value" if node.type != "assignment" else "right")
                if value and value.type in _CALLABLE:
                    kind = "function"
                if tool == SYMBOLS or (tool == DEFINITION and args["symbol"] in (label, qualified)):
                    yield {
                        "name": label,
                        "qualified_name": qualified,
                        "kind": kind,
                        **_location(decl),
                        "end_line": node.end_point.row + 1,
                    }
                if kind not in {"variable", "field"}:
                    scope = qualified[:512]
            else:
                decl = None
        if (
            tool == REFERENCES
            and node.type in _IDENTIFIERS
            and _label(node) == args["symbol"]
            and ("scope" not in args or args["scope"] == scope)
            and not _parameter(node)
        ):
            yield {"name": args["symbol"], "scope": scope, "receiver": _receiver(node), **_location(node)}
        stack.extend((child, scope) for child in reversed(node.named_children) if child != decl)


def navigate(tool: str, arguments: dict, *, grant_key: str | None = None) -> dict:
    if not grant_key:
        raise AppError(ErrorCode.POLICY_DENIED, "本地目录授权无效", status_code=403)
    limit = arguments.get("limit", 50)
    paths = arguments["paths"]
    results = []
    total = 0
    errors = []
    for path in paths:
        language = _LANGUAGES.get(PurePath(path).suffix.lower())
        if not language:
            raise AppError(
                ErrorCode.TOOL_ARGUMENTS_INVALID,
                "代码导航仅支持 Python、JavaScript、TypeScript 和 JSX/TSX 文件。",
                status_code=422,
            )
        source = read_local_file({"path": path}, grant_key=grant_key)["text"].encode("utf8")
        root = Parser(language).parse(source).root_node
        if root.has_error:
            errors.append(path)
        for row in _rows(root, tool, arguments):
            total += 1
            if total <= limit:
                results.append({"path": path, **row})
    return {
        "files": len(paths),
        "syntax_error_files": errors,
        "total": total,
        "truncated": total > limit,
        "items": results,
        "match": "syntactic_candidates" if tool == REFERENCES else "syntax_tree",
    }


IMPLEMENTATIONS = {name: partial(navigate, name) for name in DESCRIPTIONS}
