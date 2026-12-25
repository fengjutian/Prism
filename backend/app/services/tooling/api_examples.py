"""Strict, local-only JSON examples shared by mock servers and test reports."""

import json
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_bytes

TOOLS = {
    "api.mock_start": ("从 OpenAPI 或响应示例启动本机 Mock 服务", "path", False),
    "api.mock_status": ("查看当前 Agent 的 Mock 服务状态与剩余时间", "", True),
    "api.mock_stop": ("停止指定本机 Mock 服务并释放端口", "service_id", False),
    "api.mock_history": ("查看近期请求方法、匹配模板和状态，不记录正文", "service_id", True),
    "api.mock_routes": ("预览可用模拟路由和状态码", "path", True),
    "api.request": ("向本 Agent 的 Mock 服务发送 HTTP 请求并读取 JSON", "service_id method route", True),
    "api.assert_response": (
        "检查模拟响应状态及指定 JSON Pointer 的值",
        "service_id method route expected_status pointer expected",
        True,
    ),
    "api.test_suite": ("批量执行本地接口测试并汇总断言结果", "service_id cases", True),
    "api.test_report": ("根据本地示例和用例生成独立 HTTP 测试报告", "path cases", False),
    "api.example_gaps": ("列出 OpenAPI 缺失 JSON 示例的响应", "path", True),
    "api.example_check": ("按 OpenAPI 响应模型校验内嵌 JSON 示例", "path", True),
    "api.test_template": ("从 OpenAPI 或示例生成可编辑的测试用例文件", "path", False),
}
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
FIELDS = {
    "service_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
    "method": {"type": "string", "enum": list(METHODS)},
    "route": {"type": "string", "pattern": "^/[a-zA-Z0-9_./~-]*$", "maxLength": 256},
    "expected_status": {"type": "integer", "minimum": 200, "maximum": 599},
    "pointer": {"type": "string", "maxLength": 256},
    "expected": {},
    "cases": {"type": "string", "minLength": 1, "maxLength": 512, "description": "JSON test file"},
}
LIVE = {
    "api." + k
    for k in ("mock_start", "mock_stop", "mock_status", "mock_history", "request", "assert_response", "test_suite")
}
EXTRA = {"response_status": {"type": "integer", "minimum": 200, "maximum": 599}, "body": {"type": "object"}}
CASE = {
    "type": "object",
    "properties": {
        **{k: FIELDS[k] for k in ("method", "route", "expected_status", "pointer", "expected")},
        **EXTRA,
    },
    "required": ["method", "route", "expected_status"],
    "additionalProperties": False,
    "dependentRequired": {"expected": ["pointer"], "pointer": ["expected"]},
}


def invalid():
    return AppError(ErrorCode.VALIDATION_ERROR, "请检查本地 API 示例、路由、用例及文件大小。", status_code=422)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def load(path, grant):
    raw = read_local_bytes(path, grant_key=grant)
    if len(raw) > 2 * 1024**2:
        raise ValueError
    doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    encode(doc)
    return doc


def cases(path, grant):
    values = load(path, grant)
    if not isinstance(values, list) or not 1 <= len(values) <= 30:
        raise ValueError
    validator = Draft202012Validator(CASE)
    for row in values:
        if not validator.is_valid(row):
            raise ValueError
        check_request(row)
    return values


def check_request(row):
    path = row["route"]
    if (
        row["method"] not in METHODS
        or not re.fullmatch(r"/[A-Za-z0-9_./~-]{0,255}", path)
        or "//" in path
        or any(seg in (".", "..") for seg in path.split("/"))
    ):
        raise ValueError
    if len(encode(row.get("body"))) > 65536 or re.search(r"~(?![01])", row.get("pointer", "")):
        raise ValueError


def _schema(doc, schema, depth=0, budget=None):
    """Expand a bounded subset of local model references. Reject unsupported constraints."""
    if budget is None:
        budget = [500]
    budget[0] -= 1
    if not isinstance(schema, dict) or depth > 12 or budget[0] < 0:
        raise ValueError
    if "$ref" in schema:
        ref = schema["$ref"]
        if not re.fullmatch(r"#/components/schemas/[A-Za-z0-9_.-]+", ref) or len(schema) != 1:
            raise ValueError
        return _schema(doc, doc["components"]["schemas"][ref.split("/")[-1]], depth + 1, budget)
    safe = {
        "type",
        "required",
        "enum",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "additionalProperties",
    }
    if (
        set(schema)
        - safe
        - {
            "properties",
            "items",
            "nullable",
            "description",
            "title",
            "example",
            "default",
            "format",
            "readOnly",
            "writeOnly",
            "deprecated",
        }
    ):
        raise ValueError
    out = {k: v for k, v in schema.items() if k in safe}
    if not isinstance(out.get("additionalProperties", True), bool):
        raise ValueError
    if "properties" in schema:
        out["properties"] = {k: _schema(doc, v, depth + 1, budget) for k, v in schema["properties"].items()}
    if "items" in schema:
        out["items"] = _schema(doc, schema["items"], depth + 1, budget)
    if schema.get("nullable") and isinstance(out.get("type"), str):
        out["type"] = [out["type"], "null"]
    return out


def _responses(doc):
    if not isinstance(doc, dict):
        raise ValueError
    if "openapi" not in doc:
        for key, value in doc.items():
            method, path, status, mime = key.split(" ", 3)
            if mime.split(";")[0].strip() == "application/json":
                yield method, path, status, {"example": value}
        return
    if not str(doc["openapi"]).startswith("3."):
        raise ValueError
    for path, item in doc["paths"].items():
        for verb, detail in item.items():
            if verb.upper() not in METHODS:
                continue
            for status, response in detail["responses"].items():
                entry = response.get("content", {}).get("application/json", {})
                if "example" not in entry:
                    for sample in entry.get("examples", {}).values():
                        if "value" in sample:
                            entry = {**entry, "example": sample["value"]}
                            break
                yield verb.upper(), path, status, entry


def _template(path):
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 256 or "//" in path:
        raise ValueError
    parts = path.split("/")[1:]
    for s in parts:
        if s in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.~-]*|\{[A-Za-z0-9_-]+\}", s):
            raise ValueError
    return "/" + "/".join("{}" if s.startswith("{") else s for s in parts)


def examples(doc, op):
    routes = {}
    rows = []
    total = 0
    for i, (method, path, code, entry) in enumerate(_responses(doc)):
        if i >= 200 or method not in METHODS or len(path) > 256:
            raise ValueError
        row = {"method": method, "route": path, "status": code}
        if "example" not in entry or not re.fullmatch("[2-5][0-9]{2}", code) or code in ("204", "205", "304"):
            if op in ("example_gaps", "example_check"):
                rows.append({**row, "issue": "no_json_example_or_unsupported_status"})
            continue
        if op == "example_gaps":
            continue
        value = entry["example"]
        if op == "example_check":
            if not entry.get("schema"):
                rows.append({**row, "issue": "no_schema"})
                continue
            try:
                schema = _schema(doc, entry["schema"])
                Draft202012Validator.check_schema(schema)
                err = next(Draft202012Validator(schema).iter_errors(value), None)
                if err:
                    rows.append({**row, "issue": err.validator, "path": list(err.path)})
            except (ValueError, KeyError, TypeError, SchemaError):
                rows.append({**row, "issue": "unsupported_schema"})
            continue
        key = (method, _template(path))
        status = int(code)
        body = encode(value)
        total += len(body)
        if status in routes.get(key, {}) or len(body) > 65536 or total > 2 * 1024**2:
            raise ValueError
        routes.setdefault(key, {})[status] = body
        rows.append({**row, "status": status})
    if op in ("example_gaps", "example_check"):
        return {"issues": rows, "checked": sum(1 for _ in _responses(doc))}
    if not routes:
        raise ValueError
    if op == "mock_routes":
        return {"routes": rows}
    if op == "test_template":
        return "json", encode(
            [
                {
                    "method": r["method"],
                    "route": re.sub(r"\{[^}]+\}", "1", r["route"]),
                    "response_status": r["status"],
                    "expected_status": r["status"],
                }
                for r in rows[:30]
            ]
        )
    return routes
