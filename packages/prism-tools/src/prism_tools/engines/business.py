"""Bounded attachment routing for the five standalone business kits."""

import io
import zipfile
from functools import partial
from importlib import import_module

from . import business_data, business_review, business_text, insights

_LOADERS = {
    key: partial(import_module, module)
    for key, module in {
        "office": "prism_tools.engines.business_office",
        "parquet": "prism_tools.engines.business_parquet",
    }.items()
}


def optional(extra):
    try:
        return _LOADERS[extra]()
    except ImportError as exc:
        raise ImportError(f"Install prism-tools[{extra}]") from exc


def run(kind, op, a, reader, embed, embedding_name, index):
    if op == "amount_uppercase":
        return {"uppercase": business_data.uppercase(a["amount"])}
    paths = a.get("paths", [a.get("path")])
    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= 50
        or not all(isinstance(p, str) and p for p in paths)
        or len(set(paths)) != len(paths)
    ):
        raise ValueError("Expected 1-50 distinct input names")
    if len(paths) != 2 and (
        op
        in {
            "diff",
            "compare",
            "compare_workbooks",
            "version_diff",
            "fuzzy_join",
            "composite_diff",
            "group_reconcile",
            "diff_report",
        }
        or (op == "reconcile" and kind != "excel")
    ):
        raise ValueError("Expected two inputs")
    if op in {"hybrid_search", "rerank"}:
        hits = insights.analyze("knowledge.search", a, reader, embed, embedding_name, index)
        if op == "rerank":
            return sorted(
                hits, key=lambda h: (a["query"].casefold() in h["text"].casefold(), h["score"]), reverse=True
            )
        return {"mode": "hybrid" if embed else "bm25", "hits": hits}
    raw = {p: reader(p) for p in paths}
    expanded = 0
    for body in raw.values():
        if body.startswith(b"PK\x03\x04"):
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                expanded += sum(m.file_size for m in z.infolist())
            if expanded > 32 * 1024**2:
                raise ValueError("Expanded Office files exceed 32 MiB")
    if op == "diff_report":
        return business_review.report(optional("office"), list(raw.values()))
    if kind == "excel":
        return optional("office").excel(op, a, list(raw.values()))
    body = raw[paths[0]]
    if op == "parquet":
        return optional("parquet").convert(body)
    if op == "extract_tables":
        return optional("office").tables(body)
    docs = {}
    remaining = 1024**2
    for p, b in raw.items():
        text = optional("office").extract(b) if b.startswith((b"%PDF", b"PK\x03\x04")) else b.decode("utf-8-sig")
        remaining -= len(text.encode())
        if remaining < 0:
            raise ValueError("Extracted text exceeds 1 MiB")
        docs[p] = text
    if op in {"group_reconcile", "composite_diff"}:
        return business_review.compare([insights.table(t) for t in docs.values()], a)
    if op in {"validate_fields", "quote_context"}:
        return business_review.review(docs, a)
    if kind in {"document", "knowledge"} or op == "invoice_parse":
        return business_text.analyze(op, a, docs)
    return business_data.analyze(op, a, [insights.table(t) for t in docs.values()])
