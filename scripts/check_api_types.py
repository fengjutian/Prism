#!/usr/bin/env python3
"""校验前端手写类型与后端 OpenAPI 契约没有「反向漂移」。

前端的接口类型允许少于后端：UI 不消费的字段不必声明。
但不允许多：多出来的字段说明界面按一个后端根本不返回的字段写了逻辑，
运行时只会拿到 undefined，而 TypeScript 完全不会报错。

本脚本把每个能对上号的 TS 接口与对应 schema 的字段名做集合比较：
  - 前端独有字段 → 报错退出（真正的 bug 方向）
  - 后端独有字段 → 仅提示（正常，UI 按需消费）

配对规则：`Foo` 优先配 `Foo`，否则配 `FooRead`（后端读取模型统一后缀）。

用法：
    backend/.venv/Scripts/python scripts/check_api_types.py
    # CI 里由 backend job 执行（该 job 已装好后端依赖）
"""

from __future__ import annotations

import re
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

_load_main = partial(import_module, "app.main")


ROOT = Path(__file__).resolve().parents[1]
TYPES_TS = ROOT / "frontend" / "src" / "types.ts"

#: 允许存在的「前端独有」字段：{TS 类型名: {字段名, ...}}。
#: 只应加入纯粹的 UI 状态字段；后端真的该返回却没有的，请先去补后端。
ALLOWED_FRONTEND_ONLY: dict[str, set[str]] = {}


def load_frontend_interfaces() -> dict[str, list[str]]:
    interfaces: dict[str, list[str]] = {}
    for path in (TYPES_TS, *sorted(TYPES_TS.with_suffix("").rglob("*.ts"))):
        parsed = parse_interfaces(path.read_text(encoding="utf-8"))
        duplicates = interfaces.keys() & parsed.keys()
        if duplicates:
            raise ValueError(f"Duplicate frontend interfaces in {path}: {', '.join(sorted(duplicates))}")
        interfaces.update(parsed)
    return interfaces


def load_schemas() -> dict:
    sys.path.insert(0, str(ROOT / "backend"))
    app = _load_main().app

    return app.openapi()["components"]["schemas"]


def parse_interfaces(text: str) -> dict[str, list[str]]:
    """提取 `export interface X { ... }` 的顶层字段名（支持嵌套对象字面量）。"""
    out: dict[str, list[str]] = {}
    for match in re.finditer(r"^export interface (\w+)\s*\{", text, re.M):
        name = match.group(1)
        start = match.end() - 1
        depth = 0
        end = start
        while end < len(text):
            if text[end] == "{":
                depth += 1
            elif text[end] == "}":
                depth -= 1
                if depth == 0:
                    break
            end += 1
        body = text[start + 1 : end]

        chunks: list[str] = []
        buf: list[str] = []
        # 注释里可能带 `:` / `;`，先剥掉：否则「带 JSDoc 的字段」会被漏读，
        # 既会把已有字段误报成缺失，也会漏掉真正的「前端多出字段」。
        plain = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
        plain = re.sub(r"//[^\n]*", "", plain)
        depth = 0
        for ch in plain:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            if ch in ";," and depth == 0:
                chunks.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
        chunks.append("".join(buf))

        fields = []
        for chunk in chunks:
            prop = re.match(r"\s*(\w+)\s*\??\s*:", chunk)
            if prop:
                fields.append(prop.group(1))
        out[name] = fields
    return out


def schema_properties(schemas: dict, name: str, _seen: set[str] | None = None) -> list[str]:
    seen = _seen or set()
    if name in seen:
        return []
    seen.add(name)
    schema = schemas[name]
    if "properties" in schema:
        return list(schema["properties"])
    fields: list[str] = []
    for combinator in ("allOf", "anyOf", "oneOf"):
        for part in schema.get(combinator, []):
            ref = part.get("$ref")
            if ref:
                fields += schema_properties(schemas, ref.rsplit("/", 1)[-1], seen)
            fields += list(part.get("properties", {}))
    return fields


def main() -> int:
    schemas = load_schemas()
    ts_types = load_frontend_interfaces()

    checked = 0
    violations: list[tuple[str, str, list[str]]] = []
    backend_only_total = 0

    for ts_name, ts_fields in ts_types.items():
        schema_name = ts_name if ts_name in schemas else f"{ts_name}Read"
        if schema_name not in schemas:
            continue
        checked += 1
        allowed = ALLOWED_FRONTEND_ONLY.get(ts_name, set())
        extra = sorted(set(ts_fields) - set(schema_properties(schemas, schema_name)) - allowed)
        if extra:
            violations.append((ts_name, schema_name, extra))
        backend_only_total += len(set(schema_properties(schemas, schema_name)) - set(ts_fields))

    print(f"checked {checked} matched types; backend-only fields (ok): {backend_only_total}")

    if not violations:
        print("OK: no frontend-only fields")
        return 0

    print(f"\nFAIL: {len(violations)} type(s) declare fields the backend does not return:")
    for ts_name, schema_name, extra in violations:
        print(f"  {ts_name} (schema {schema_name}): {', '.join(extra)}")
    print(
        "\nFix by dropping the field from the frontend type, or add it to the backend "
        "response model. If it is genuinely UI-only state, add it to ALLOWED_FRONTEND_ONLY."
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
