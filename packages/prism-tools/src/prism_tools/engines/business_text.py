"""Deterministic text evidence. Never modifies original files."""

import re
from collections import Counter, defaultdict
from datetime import date
from difflib import unified_diff
from itertools import combinations
from pathlib import PurePath

from .business_data import money, numeric, threshold

PII = re.compile(
    r"(?P<email>[\w.+-]{1,128}@[\w.-]{1,255}\.\w+)|(?P<id>(?<!\d)\d{17}[\dxX](?!\d))|"
    r"(?P<phone>(?<!\d)1[3-9]\d{9}(?!\d))"
)
DATE = re.compile(r"(?<!\d)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?(?!\d)")
ENTITY = re.compile(r"[\u4e00-\u9fff]{2,24}(?:公司|大学|集团|银行)|\b[A-Z][A-Za-z0-9_-]+\b")
FIELD = re.compile(r"^\s*([^:：=\n]{1,80}?)\s*[:：=]\s*(.+?)\s*$")


def fields(lines):
    result = defaultdict(list)
    for p, i, line in lines:
        if m := FIELD.match(line):
            result[m[1]].append({"path": p, "line": i, "value": m[2]})
    return result


def extract(schema, values):
    cast = {"string": str, "integer": int, "number": numeric}
    out = {}
    for k, spec in schema["properties"].items():
        if k in values:
            out[k] = cast[spec.get("type", "string")](values[k][0]["value"])
    return {"fields": out, "missing": [k for k in schema.get("required", []) if k not in out]}


def iso(match):
    return date(*map(int, match.groups())).isoformat()


def entities(line):
    return set(ENTITY.findall(line)) | {iso(m) for m in DATE.finditer(line)}


def strings(items):
    if (
        not isinstance(items, list)
        or not 1 <= len(items) <= 100
        or not all(isinstance(s, str) and s for s in items)
    ):
        raise ValueError("Expected 1-100 nonempty strings")
    return items


def analyze(op, a, docs):
    text = next(iter(docs.values()))
    lines = [(p, i, s) for p, t in docs.items() for i, s in enumerate(t.splitlines(), 1)]
    if len(lines) > 50000:
        raise ValueError("Too many lines")
    if op in {"compare", "version_diff"}:
        left, right = docs.values()
        if len(lines) > 10000:
            raise ValueError("Too many lines for comparison")
        return {"diff": list(unified_diff(left.splitlines(), right.splitlines(), *docs, lineterm=""))}
    if op == "redact":
        return "txt", PII.sub("[REDACTED]", text).encode()
    if op == "detect_pii":
        return [{"type": m.lastgroup, "start": m.start(), "end": m.end()} for m in PII.finditer(text)]
    if op == "classify":
        scores = {
            k: sum(text.casefold().count(s.casefold()) for s in strings(words)) for k, words in a["labels"].items()
        }
        return {"label": max(scores, key=scores.get) if any(scores.values()) else None, "scores": scores}
    if op == "batch_rename":
        suggestions = {}
        for n, (p, t) in enumerate(docs.items(), 1):
            title = next((s.strip() for s in t.splitlines() if s.strip()), "untitled")
            title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", title[:80])
            suffix = re.sub(r"[^.a-zA-Z0-9]", "", PurePath(p).suffix)
            suggestions[p] = f"{n:03}-{title}{suffix}"
        return suggestions
    if op == "timeline":
        events = []
        for _, i, s in lines:
            dates = sorted({iso(m) for m in DATE.finditer(s)})
            if len(dates) > 10 or len(events) + len(dates) > 1000:
                raise ValueError("Too many events")
            events.extend({"date": d, "line": i, "text": s} for d in dates)
        return sorted(events, key=lambda e: e["date"])
    if op in {"citation", "verify_citations"}:
        queries = strings([a["query"]] if op == "citation" else a["quotes"])
        return {
            q: [{"path": p, "line": i, "column": s.index(q) + 1} for p, i, s in lines if q in s][:100]
            for q in queries
        }
    if op == "coverage":
        topics = strings(a["topics"])
        found = {q: [p for p, t in docs.items() if q.casefold() in t.casefold()] for q in topics}
        return {"sources": found, "missing": [q for q in topics if not found[q]]}
    if op == "deduplicate":
        t = threshold(a)
        grams = {}
        for p, content in docs.items():
            s = " ".join(content.casefold().split())
            grams[p] = {s[i : i + 3] for i in range(max(1, len(s) - 2))}
        hits = []
        for p, q in combinations(docs, 2):
            score = len(grams[p] & grams[q]) / len(grams[p] | grams[q])
            if score >= t:
                hits.append({"paths": [p, q], "score": score})
        return hits
    if op in {"entity_extract", "graph"}:
        nodes = Counter()
        edges = Counter()
        for _, _, s in lines:
            names = sorted(entities(s))
            if len(names) > 100 or len(edges) > 50000:
                raise ValueError("Too many entities")
            nodes.update(names)
            edges.update(combinations(names, 2))
        if op == "entity_extract":
            return dict(nodes)
        return {
            "nodes": dict(nodes),
            "edges": [{"source": u, "target": v, "count": n} for (u, v), n in edges.items()],
        }
    values = fields(lines)
    if op == "extract_fields":
        return extract(a["schema"], values)
    if op == "invoice_parse":
        aliases = {
            "invoice_number": ["发票号码", "发票号", "invoice_number"],
            "date": ["开票日期", "date"],
            "amount": ["价税合计", "金额", "amount"],
            "seller": ["销售方", "seller"],
            "buyer": ["购买方", "buyer"],
        }
        out = {
            k: next((values[s][0]["value"] for s in names if s in values), None) for k, names in aliases.items()
        }
        if out["amount"]:
            out["amount"] = str(money(out["amount"].lstrip("￥¥").replace(",", "")))
        if out["date"] and (m := DATE.search(out["date"])):
            out["date"] = iso(m)
        return out
    if op == "stale_check":
        as_of = date.fromisoformat(a["as_of"]).isoformat()
        expiry = {p: [] for p in docs}
        for k in ("expires", "到期日", "有效期至"):
            for item in values[k]:
                if m := DATE.search(item["value"]):
                    expiry[item["path"]].append(iso(m))
        return {p: ("unknown" if not v else "expired" if min(v) < as_of else "current") for p, v in expiry.items()}
    return {k: v for k, v in values.items() if len({r["value"] for r in v}) > 1}
