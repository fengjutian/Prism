"""Bounded analysis of caller-selected attachments."""

import codecs
import csv
import hashlib
import io
import json
import math
import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import PurePath

SIGNATURES = {
    b"%PDF-": "pdf",
    b"PK\x03\x04": "zip",
    b"\x89PNG\r\n\x1a\n": "png",
    b"\xff\xd8\xff": "jpeg",
    b"7z\xbc\xaf\x27\x1c": "7z",
    b"SQLite format 3\0": "sqlite",
    b"\x1f\x8b": "gzip",
    b"Rar!\x1a\x07": "rar",
}


def encoding(body):
    for bom, codec in [
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ]:
        if body.startswith(bom):
            return codec
    try:
        body.decode()
        return "utf-8"
    except UnicodeDecodeError:
        return None


def tokens(text):
    return Counter(re.findall(r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+", text.casefold()))


def corpus(op, docs, args):
    counts = {key: tokens(value) for key, value in docs.items()}
    if op == "similar":
        if len(counts) != 2:
            raise ValueError("Expected two documents")
        a, b = counts.values()
        return {"jaccard": len(a.keys() & b.keys()) / max(1, len(a.keys() | b.keys()))}
    index = defaultdict(dict)
    for key, terms in counts.items():
        for term, n in terms.items():
            index[term][key] = n
    if op == "index":
        return dict(index)
    scores = Counter()
    for term in tokens(args["query"]):
        matches = index.get(term, {})
        for key, n in matches.items():
            scores[key] += math.log1p(n) * (1 + math.log(len(docs) / len(matches)))
    return [{"path": key, "score": value} for key, value in scores.most_common()]


def table(text):
    rows = json.loads(text) if text.lstrip().startswith("[") else list(csv.DictReader(io.StringIO(text)))
    if (
        not rows
        or len(rows) > 50000
        or not all(
            isinstance(r, dict)
            and all(isinstance(k, str) and isinstance(v, str | int | float | bool | None) for k, v in r.items())
            for r in rows
        )
    ):
        raise ValueError("Expected 1-50000 flat CSV or JSON records")
    return rows


def relational(op, tables, a):
    rows = tables[0]
    columns = dict.fromkeys(k for r in rows for k in r)
    if len(columns) * len(rows) > 500000:
        raise ValueError("Too many cells")
    if op == "missing":
        return {k: sum(r.get(k) in ("", None) for r in rows) for k in columns}
    if op == "fill_null":
        return [{k: a["value"] if r.get(k) in ("", None) else r[k] for k in columns} for r in rows]
    if op == "quantiles":
        values = [float(r[a["column"]]) for r in rows if r[a["column"]] not in ("", None)]
        if not values or not all(map(math.isfinite, values)):
            raise ValueError("Expected finite numbers")
        return dict(
            zip(
                ("q1", "median", "q3"),
                statistics.quantiles(values, method="inclusive") if len(values) > 1 else values * 3,
                strict=True,
            )
        )
    if op == "pivot":
        pairs = Counter((r[a["row"]], r[a["column"]]) for r in rows)
        return [{"row": x, "column": y, "count": n} for (x, y), n in pairs.items()]
    key = a["key"]
    if op == "unique_key":
        values = Counter(r[key] for r in rows)
        return {"duplicates": [k for k, v in values.items() if v > 1], "missing": values[None] + values[""]}
    if op == "unpivot":
        return [{"id": r[key], "field": k, "value": v} for r in rows for k, v in r.items() if k != key]
    if len(tables) != 2:
        raise ValueError("Expected two tables")
    lookup = defaultdict(list)
    for r in tables[1]:
        if r[key] is not None:
            lookup[r[key]].append(r)
    output = []
    budget = 8 * 1024**2
    for r in rows:
        for other in lookup.get(r[key], []):
            budget -= len(json.dumps([r, other]))
            if budget < 0 or len(output) >= 20000:
                raise ValueError("Join result too large")
            output.append({"left": r, "right": other})
    return output


def openapi(op, obj):
    if op == "servers":
        return obj.get("servers", [])
    if op == "security":
        return obj.get("components", {}).get("securitySchemes", obj.get("securityDefinitions", {}))
    result = []
    for path, item in obj["paths"].items():
        for method, action in item.items():
            if method not in ["get", "put", "post", "delete", "patch", "options", "head", "trace"]:
                continue
            entry = {"method": method.upper(), "path": path}
            if op == "response_matrix":
                result.append({**entry, "statuses": list(action.get("responses", {}))})
            else:
                policies = action.get("security", obj.get("security", []))
                if not policies or {} in policies:
                    result.append(entry)
    return result


def analyze(name, a, reader):
    kind, op = name.split(".")
    if op == "verify_manifest":
        manifest = a["manifest"]
        if not isinstance(manifest, dict) or not manifest or len(manifest) > 200:
            raise ValueError("Expected a filename to SHA-256 mapping")
        return {k: hashlib.sha256(reader(k)).hexdigest() == v for k, v in manifest.items()}
    paths = a.get("paths", [a.get("path")])
    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= 200
        or not all(isinstance(p, str) and p for p in paths)
        or len(set(paths)) != len(paths)
    ):
        raise ValueError("Expected unique filenames")
    if op == "group_extensions":
        return dict(Counter(PurePath(p).suffix.lower() for p in paths))
    body = reader(paths[0])
    if op == "detect_type":
        return {"type": next((v for k, v in SIGNATURES.items() if body.startswith(k)), "unknown")}
    if op == "encoding":
        return {"encoding": encoding(body)}
    raw = {p: reader(p) for p in paths}
    if sum(map(len, raw.values())) > 1024**2:
        raise ValueError("Analysis limited to 1 MiB of text")
    docs = {p: b.decode(encoding(b) or "utf-8") for p, b in raw.items()}
    text = docs[paths[0]]
    if kind == "data":
        return relational(op, [table(t) for t in docs.values()], a)
    if kind == "api":
        return openapi(op, json.loads(text))
    if op == "chunk":
        return [{"offset": i, "text": text[i : i + 1000]} for i in range(0, len(text), 1000)]
    if kind == "knowledge":
        return corpus(op, docs, a)
    if op == "normalize":
        return "txt", unicodedata.normalize("NFKC", text).encode()
    if op == "frequencies":
        return dict(tokens(text).most_common(1000))
    if op == "line_endings":
        return dict(Counter(re.findall(r"\r\n|\r|\n", text)))
    if op == "unique_lines":
        return "txt", "\n".join(dict.fromkeys(text.splitlines())).encode()
    query = a["query"]
    if not isinstance(query, str) or not 1 <= len(query) <= 100 or len(text) > 50000:
        raise ValueError("Expected query of 1-100 characters and up to 50000 input characters")
    scores = [
        {"line": i, "score": SequenceMatcher(None, query, line[:500]).ratio()}
        for i, line in enumerate(text.splitlines(), 1)
    ]
    return sorted(scores, key=lambda x: -x["score"])[:20]
