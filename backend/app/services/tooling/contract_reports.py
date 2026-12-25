"""Offline OpenAPI 3 and basic JSON schema. No remote resolvers, regex or network access."""

import json
import re
from collections import Counter

from jsonschema import Draft202012Validator

_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
_TYPES = {"null", "boolean", "number", "integer", "string", "object", "array"}


def _check(schema, depth=0):
    if (
        depth > 20
        or not isinstance(schema, dict)
        or set(schema)
        - {"type", "required", "properties", "items", "additionalProperties", "description", "title", "$schema"}
    ):
        raise ValueError
    if schema.get("type") not in _TYPES or not isinstance(schema.get("additionalProperties", True), bool):
        raise ValueError
    for sub in schema.get("properties", {}).values():
        _check(sub, depth + 1)
    if "items" in schema:
        _check(schema["items"], depth + 1)


def _infer(v):
    if isinstance(v, dict):
        return {"type": "object", "properties": {k: _infer(x) for k, x in v.items()}, "required": list(v)}
    if isinstance(v, list):
        if v:
            item = _infer(v[0])
            if all(_infer(x) == item for x in v[1:]):
                return {"type": "array", "items": item}
        return {"type": "array"}
    return {"type": {bool: "boolean", int: "integer", float: "number", str: "string", type(None): "null"}[type(v)]}


def _walk(v, path=""):
    yield path, v
    if isinstance(v, dict | list):
        for k, sub in v.items() if isinstance(v, dict) else enumerate(v):
            yield from _walk(sub, path + "/" + str(k).replace("~", "~0").replace("/", "~1"))


def _ops(doc):
    if not isinstance(doc, dict) or not str(doc.get("openapi", "")).startswith("3."):
        raise ValueError
    return {
        (method.upper() + " " + path): detail
        for path, item in doc["paths"].items()
        for method, detail in item.items()
        if method in _METHODS
    }


def _body(obj):
    return "json", json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False).encode()


def report(op, a, inputs):
    docs = [json.loads(b.decode("utf-8-sig")) for b in inputs]
    for value in docs:
        if sum(len(k) + 1 for k, _ in _walk(value)) > 4000000:
            raise ValueError
    doc = docs[0]
    if op == "validate":
        _check(doc)
        Draft202012Validator.check_schema(doc)
        issues = []
        for err in Draft202012Validator(doc).iter_errors(docs[1]):
            issues.append({"path": list(err.path), "constraint": err.validator})
            if len(issues) >= 100:
                break
        return {"valid": not issues, "issues": issues}
    if op == "infer":
        return _body(_infer(doc))
    if op == "json_diff":
        x, y = [{k: (type(v), v if not isinstance(v, dict | list) else None) for k, v in _walk(d)} for d in docs]
        return {
            "added": sorted(y.keys() - x.keys())[:100],
            "removed": sorted(x.keys() - y.keys())[:100],
            "changed": sorted(k for k in x.keys() & y.keys() if x[k] != y[k])[:100],
        }
    ops = _ops(doc)
    models = doc.get("components", {}).get("schemas", {})
    if op == "summary":
        return {
            "version": doc["openapi"],
            "title": doc.get("info", {}).get("title"),
            "paths": len(doc["paths"]),
            "operations": len(ops),
            "schemas": len(models),
        }
    if op == "diff":
        newer = _ops(docs[1])
        return {
            "removed": sorted(ops.keys() - newer.keys()),
            "added": sorted(newer.keys() - ops.keys()),
            "modified": sorted(k for k in ops.keys() & newer.keys() if ops[k] != newer[k]),
        }
    if op == "markdown":
        return "md", (
            "# API\n\n" + "\n".join(f"- `{k}` {v.get('summary', '')}" for k, v in ops.items()) + "\n"
        ).encode()
    if op == "tags":
        return {"counts": Counter(t for d in ops.values() for t in d.get("tags", []))}
    if op == "operation_ids":
        ids = Counter(d["operationId"] for d in ops.values() if d.get("operationId"))
        return {
            "missing": [k for k, v in ops.items() if not v.get("operationId")],
            "duplicates": [i for i, n in ids.items() if n > 1],
        }
    if op == "local_refs":
        pointers = {"#" + p for p, _ in _walk(doc)}
        refs = {v["$ref"] for _, v in _walk(doc) if isinstance(v, dict) and "$ref" in v}
        return {
            "unresolved": sorted(r for r in refs if r.startswith("#") and r not in pointers),
            "external_skipped": sum(not r.startswith("#") for r in refs),
        }
    if op == "models":
        return {"models": {k: len(v.get("properties", {})) for k, v in models.items()}}
    if op == "required":
        return {"required": {k: v.get("required", []) for k, v in models.items()}}
    if op == "enums":
        return {"enums": {k: v["enum"] for k, v in _walk(models) if isinstance(v, dict) and "enum" in v}}
    rows = {}
    for k, v in ops.items():
        path = k.split(" ", 1)[1]
        if op == "operations":
            rows[k] = v.get("operationId")
        elif op == "deprecated":
            if v.get("deprecated"):
                rows[k] = True
        elif op in ("parameters", "path_params"):
            params = [*doc["paths"][path].get("parameters", []), *v.get("parameters", [])]
            if op == "parameters":
                rows[k] = [[p.get("name"), p.get("in"), p.get("required", False)] for p in params]
            else:
                names = {p["name"] for p in params if p.get("in") == "path" and p.get("required")}
                diff = names.symmetric_difference(re.findall(r"\{([^}]+)\}", path))
                if diff:
                    rows[k] = sorted(diff)
        elif op == "request_types":
            rows[k] = sorted(v.get("requestBody", {}).get("content", {}))
        elif op == "responses":
            rows[k] = sorted(v.get("responses", {}))
        else:
            for status, response in v.get("responses", {}).items():
                for mime, entry in response.get("content", {}).items():
                    if "example" in entry:
                        rows[f"{k} {status} {mime}"] = entry["example"]
    return _body(rows) if op == "mock" else {"items": rows}
