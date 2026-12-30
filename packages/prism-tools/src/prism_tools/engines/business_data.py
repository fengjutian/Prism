"""Tabular analysis. Money is represented as decimal strings in reports."""

import math
import statistics as stats
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from difflib import SequenceMatcher


def money(value):
    try:
        n = Decimal(str(value).strip())
        if not n.is_finite() or abs(n) >= 10**16:
            raise ValueError("Invalid amount")
        return n.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("Invalid amount") from exc


def uppercase(value):
    n = money(value)
    if abs(n) >= 10**12:
        raise ValueError("Expected amount below one trillion")
    digits = "零壹贰叁肆伍陆柒捌玖"
    whole, fraction = divmod(int(abs(n) * 100), 100)
    result = ""
    gap = False
    for power, unit in ((8, "亿"), (4, "万"), (0, "")):
        group = whole // 10**power % 10000
        if not group:
            gap = bool(result)
            continue
        if result and (gap or group < 1000):
            result += "零"
        gap = False
        block = ""
        for d, u in zip(f"{group:04}", "仟佰拾 ", strict=True):
            if d == "0":
                gap = bool(block)
            else:
                block += ("零" if gap else "") + digits[int(d)] + u.strip()
                gap = False
        result += block + unit
        gap = False
    jiao, fen = divmod(fraction, 10)
    tail = digits[jiao] + "角" if jiao else ("零" if whole and fen else "")
    tail += digits[fen] + "分" if fen else "整"
    return ("负" if n < 0 else "") + (result or "零") + "元" + tail


def keyed(rows, key):
    index = {}
    for row in rows:
        v = row[key]
        k = str(v).strip()
        if v is None or not k or k in index:
            raise ValueError("Expected unique nonblank keys")
        index[k] = row
    return index


def compare(tables, a):
    left, right = [keyed(rows, a["key"]) for rows in tables]
    result = {
        "removed": [k for k in left if k not in right],
        "added": [k for k in right if k not in left],
        "changed": [],
        "matched": [],
    }
    tol = money(a.get("tolerance", 0))
    if tol < 0:
        raise ValueError("Negative tolerance")
    for k, lrow in left.items():
        if k not in right:
            continue
        rrow = right[k]
        if "amount" in a:
            col = a["amount"]
            delta = money(rrow[col]) - money(lrow[col])
            if abs(delta) > tol:
                result["changed"].append({"key": k, "delta": str(delta)})
                continue
        elif lrow != rrow:
            result["changed"].append({"key": k, "before": lrow, "after": rrow})
            continue
        result["matched"].append(k)
    return result


def threshold(a):
    t = float(a["threshold"])
    if not 0 <= t <= 1:
        raise ValueError("Threshold outside [0,1]")
    return t


def numeric(value):
    n = float(value)
    if not math.isfinite(n):
        raise ValueError("Expected finite number")
    return n


def validate(rows, rules):
    issues = []
    for col, rule in rules.items():
        if not isinstance(rule, dict) or set(rule) - {"required", "min", "max", "enum"}:
            raise ValueError("Unknown validation rule")
        for i, r in enumerate(rows, 1):
            v = r.get(col)
            if v in ("", None):
                ok = not rule.get("required")
            else:
                try:
                    ok = (
                        ("min" not in rule or numeric(v) >= numeric(rule["min"]))
                        and ("max" not in rule or numeric(v) <= numeric(rule["max"]))
                        and ("enum" not in rule or v in rule["enum"])
                    )
                except (ValueError, TypeError):
                    ok = False
            if not ok:
                issues.append({"row": i, "column": col})
    return issues


def finance(op, a, rows):
    if op == "invoice_duplicate":
        ids = [str(r["invoice_number"]).strip() for r in rows]
        if any(r["invoice_number"] is None or not k for r, k in zip(rows, ids, strict=True)):
            raise ValueError("Missing invoice number")
        return {k: v for k, v in Counter(ids).items() if v > 1}
    if op == "bank_statement":
        return [
            {
                "date": date.fromisoformat(r["date"]).isoformat(),
                "id": str(r["id"]),
                "amount": str(
                    money(r["amount"]) if "amount" in r else money(r["credit"] or 0) - money(r["debit"] or 0)
                ),
            }
            for r in rows
        ]
    if op == "expense_check":
        return [
            {"row": i, "reason": "unknown_category" if r["category"] not in a["limits"] else "over_limit"}
            for i, r in enumerate(rows, 1)
            if r["category"] not in a["limits"] or money(r["amount"]) > money(a["limits"][r["category"]])
        ]
    if op == "budget_variance":
        return [{**r, "variance": str(money(r["actual"]) - money(r["budget"]))} for r in rows]
    as_of = date.fromisoformat(a["as_of"])
    buckets = Counter()
    for r in rows:
        age = (as_of - date.fromisoformat(r["due_date"])).days
        bucket = (
            "current"
            if age <= 0
            else "1-30"
            if age <= 30
            else "31-60"
            if age <= 60
            else "61-90"
            if age <= 90
            else "91+"
        )
        buckets[bucket] += money(r["amount"])
    return {k: str(v) for k, v in buckets.items()}


def analyze(op, a, tables):
    rows = tables[0]
    if op in {"diff", "reconcile"}:
        return compare(tables, a)
    if op == "fuzzy_join":
        key = a["key"]
        t = threshold(a)
        if len(rows) * len(tables[1]) > 50000 or any(len(str(r[key])) > 100 for tab in tables for r in tab):
            raise ValueError("Too many comparisons or key too long")
        candidates = [
            (i, str(v[key]).strip().casefold())
            for i, v in enumerate(tables[1])
            if v[key] is not None and str(v[key]).strip()
        ]
        if not candidates:
            return []
        hits = []
        for r in rows:
            s = str(r[key]).strip().casefold()
            if not s or r[key] is None:
                continue
            score, i = max((SequenceMatcher(None, s, value).ratio(), -i) for i, value in candidates)
            if score >= t:
                hits.append({"left": r, "right": tables[1][-i], "score": score})
        return hits
    if op == "profile":
        columns = dict.fromkeys(k for r in rows for k in r)
        if len(columns) * len(rows) > 500000:
            raise ValueError("Too many cells")
        return {
            "rows": len(rows),
            "columns": {
                k: {
                    "missing": sum(r.get(k) in ("", None) for r in rows),
                    "distinct": len({r[k] for r in rows if r.get(k) not in ("", None)}),
                }
                for k in columns
            },
        }
    if op == "mask":
        cols = a["columns"]
        if not isinstance(cols, list) or not cols or set(cols) - {k for r in rows for k in r}:
            raise ValueError("Expected existing columns")
        return [{k: "***" if k in cols else v for k, v in r.items()} for r in rows]
    if op == "validate":
        return validate(rows, a["rules"])
    if op == "correlation":
        return {
            "correlation": stats.correlation(
                [numeric(r[a["x"]]) for r in rows], [numeric(r[a["y"]]) for r in rows]
            )
        }
    if op in {"forecast", "anomaly"}:
        values = [numeric(r[a["column"]]) for r in rows]
        if op == "forecast":
            steps = a["steps"]
            if type(steps) is not int or not 1 <= steps <= 365:
                raise ValueError("Expected 1-365 steps")
            m, b = stats.linear_regression(range(len(values)), values)
            return [m * i + b for i in range(len(values), len(values) + steps)]
        low, _, high = stats.quantiles(values, method="inclusive")
        margin = 1.5 * (high - low)
        return [{"row": i, "value": v} for i, v in enumerate(values, 1) if not low - margin <= v <= high + margin]
    return finance(op, a, rows)
