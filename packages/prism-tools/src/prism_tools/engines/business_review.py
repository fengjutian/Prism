"""Cross-file reconciliation and evidence reports."""

from bisect import bisect_right
from collections import defaultdict
from datetime import date
from decimal import Decimal

from .business_data import money, numeric
from .business_text import fields, strings


def compare(tables, a):
    keys = strings(a["keys"])
    if len(set(keys)) != len(keys) or len(keys) > 12:
        raise ValueError("Expected 1-12 distinct key fields")
    grouped = "amount" in a
    tolerance = money(a.get("tolerance", 0))
    if tolerance < 0:
        raise ValueError("Negative tolerance")
    indexes = []
    for rows in tables:
        index = defaultdict(list)
        for row in rows:
            key = tuple(str(row[k]).strip() for k in keys)
            if not all(key) or any(row[k] is None for k in keys):
                raise ValueError("Blank key component")
            if not grouped and key in index:
                raise ValueError("Duplicate composite key")
            index[key].append(row)
        indexes.append(index)
    left, right = indexes
    details = []
    matched = 0
    for key in sorted(left.keys() | right.keys()):
        before, after = left.get(key, []), right.get(key, [])
        status = "added" if not before else "removed" if not after else "matched"
        item = {"key": dict(zip(keys, key, strict=True))}
        if grouped:
            x, y = (sum((money(r[a["amount"]]) for r in group), Decimal("0.00")) for group in (before, after))
            item.update(
                left=str(x), right=str(y), delta=str(y - x), left_count=len(before), right_count=len(after)
            )
            if before and after and abs(y - x) > tolerance:
                status = "changed"
        elif before and after:
            old, new = before[0], after[0]
            changes = {
                k: {"before": old.get(k), "after": new.get(k)}
                for k in sorted((old.keys() | new.keys()) - set(keys))
                if k not in old or k not in new or old[k] != new[k]
            }
            if changes:
                item["fields"] = changes
                status = "changed"
        else:
            item["row"] = (before or after)[0]
        matched += status == "matched"
        if grouped or status != "matched":
            details.append({**item, "status": status})
    return {"matched": matched, "details": details}


def report(office, bodies):
    delta = office.diff(*(office.workbook(b) for b in bodies))
    book = office.Workbook()
    sheet = book.active
    sheet.title = "Changes"
    sheet.append(["Status", "Sheet", "Cell", "Before", "After"])
    for status in ("added_sheets", "removed_sheets"):
        for name in delta[status]:
            sheet.append([status])
            office.put(sheet.cell(sheet.max_row, 2), name)
    for item in delta["changes"]:
        sheet.append(["changed"])
        for i, key in enumerate(("sheet", "cell", "before", "after"), 2):
            office.put(sheet.cell(sheet.max_row, i), item[key])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for col in "ABCDE":
        sheet.column_dimensions[col].width = 28
    return "xlsx", office.save(book)


def validate(lines, schema):
    if (
        not isinstance(schema, dict)
        or set(schema) - {"type", "properties", "required"}
        or schema.get("type", "object") != "object"
    ):
        raise ValueError("Expected a flat object schema")
    props = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(props, dict) or not isinstance(required, list):
        raise ValueError("Invalid field schema")
    if required:
        strings(required)
    values = fields(lines)
    issues = [{"field": k, "issue": "missing"} for k in required if k not in values]
    casts = {"integer": int, "number": numeric, "string": str, "date": date.fromisoformat}
    for key, rule in props.items():
        if not isinstance(rule, dict) or set(rule) - {"type", "enum", "minimum", "maximum"}:
            raise ValueError("Unsupported field constraint")
        kind = rule.get("type", "string")
        if kind not in casts or ("enum" in rule and not isinstance(rule["enum"], list)):
            raise ValueError("Invalid field type or enum")
        if {"minimum", "maximum"} & rule.keys() and kind not in {"integer", "number"}:
            raise ValueError("Bounds require a numeric field")
        if len(values[key]) > 1:
            issues.append({"field": key, "issue": "duplicate", "lines": [v["line"] for v in values[key]]})
        for entry in values[key]:
            location = {"field": key, "line": entry["line"]}
            try:
                value = casts[kind](entry["value"])
            except ValueError:
                issues.append({**location, "issue": "type"})
                continue
            if "enum" in rule and value not in rule["enum"]:
                issues.append({**location, "issue": "enum"})
            if ("minimum" in rule and value < numeric(rule["minimum"])) or (
                "maximum" in rule and value > numeric(rule["maximum"])
            ):
                issues.append({**location, "issue": "range"})
    return {"valid": not issues, "issues": issues}


def review(docs, a):
    if "schema" in a:
        text = next(iter(docs.values()))
        return validate((("", i, s) for i, s in enumerate(text.splitlines(), 1)), a["schema"])
    q = a["query"]
    radius = a["radius"]
    if not isinstance(q, str) or not q.strip() or len(q) > 2000 or type(radius) is not int or not 0 <= radius <= 5:
        raise ValueError("Expected a nonblank quote and radius 0-5")
    q = q.replace("\r\n", "\n").replace("\r", "\n")
    hits = []
    budget = 1024**2
    for path, text in docs.items():
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        starts = []
        offset = 0
        for line in lines:
            starts.append(offset)
            offset += len(line) + 1
        text = "\n".join(lines)
        pos = text.find(q)
        while pos >= 0:
            first = bisect_right(starts, pos) - 1
            last = bisect_right(starts, pos + len(q) - 1) - 1
            start = max(0, first - radius)
            context = "\n".join(lines[start : last + radius + 1])
            budget -= len(context.encode())
            if len(hits) >= 100 or budget < 0:
                return {"hits": hits, "truncated": True}
            hits.append(
                {
                    "path": path,
                    "line": first + 1,
                    "column": pos - starts[first] + 1,
                    "end_line": last + 1,
                    "context_line": start + 1,
                    "context": context,
                }
            )
            pos = text.find(q, pos + len(q))
    return {"hits": hits, "truncated": False}
