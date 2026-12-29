"""Bounded file comparisons and tabular transformations with artifact-only output."""

from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path

try:
    from . import local_office
except ImportError:
    local_office = None


def _csv_value(value):
    if isinstance(value, str) and (
        value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n"))
    ):
        return "'" + value
    return value


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _records(path, text):
    ext = Path(path).suffix.lower()
    if ext in (".csv", ".tsv"):
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="," if ext == ".csv" else "\t", strict=True)
        header = next(reader)
        if len(set(header)) != len(header):
            raise ValueError
        for line in reader:
            if line:
                yield dict(zip(header, line, strict=True))
    elif ext == ".json":
        items = json.loads(text, object_pairs_hook=_unique)
        if not isinstance(items, list):
            raise ValueError
        yield from items
    elif ext == ".jsonl":
        for line in io.StringIO(text):
            if line.strip():
                yield json.loads(line, object_pairs_hook=_unique)
    else:
        raise ValueError


def _read(paths, grant):
    remaining = 8 * 1024**2
    rows = []
    columns = []
    for path in paths:
        data = grant(path)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError
        before = len(rows)
        for item in _records(path, data.decode("utf-8-sig")):
            if not isinstance(item, dict) or not 1 <= len(item) <= 100:
                raise ValueError
            if not columns:
                columns = list(item)
                if any(not k.strip() or len(k) > 128 for k in columns):
                    raise ValueError
            if rows and item.keys() != rows[0].keys():
                raise ValueError
            if len(rows) >= 10000 or (len(rows) + 1) * len(columns) > 100000:
                raise ValueError
            if any(
                isinstance(v, dict | list)
                or (isinstance(v, float) and not math.isfinite(v))
                or (isinstance(v, str) and len(v) > 32000)
                for v in item.values()
            ):
                raise ValueError
            rows.append(item)
        if len(rows) == before:
            raise ValueError
    return columns, rows


def _output(fmt, cols, rows):
    if fmt == "json":
        return fmt, json.dumps([{c: r[c] for c in cols} for r in rows], ensure_ascii=False).encode()
    if fmt == "jsonl":
        return fmt, (
            "\n".join(json.dumps({c: r[c] for c in cols}, ensure_ascii=False) for r in rows) + "\n"
        ).encode()
    matrix = [cols, *([r[c] for c in cols] for r in rows)]
    if fmt == "xlsx":
        if local_office is None:
            raise ImportError("Install prism-tools[office] for XLSX output")
        return local_office.excel("create", {"sheet": "Data", "rows": matrix}, None)
    if fmt not in ("csv", "tsv"):
        raise ValueError
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, delimiter="," if fmt == "csv" else "\t")
    for line in matrix:
        writer.writerow(_csv_value(value) for value in line)
    return fmt, buf.getvalue().encode("utf-8-sig")


def transform(op, args, grant):
    paths = args["paths"] if op == "merge" else [args["path"]]
    cols, rows = _read(paths, grant)
    if op == "inspect":
        return {
            "rows": len(rows),
            "columns": cols,
            "empty": {c: sum(r[c] is None or r[c] == "" for r in rows) for c in cols},
        }
    if op in ("select", "deduplicate"):
        keys = args["columns"]
        if not set(keys).issubset(cols):
            raise ValueError
        if op == "select":
            cols = keys
        else:
            unique = {}
            for row in rows:
                unique.setdefault(tuple((type(row[k]), row[k]) for k in keys), row)
            rows = list(unique.values())
    elif op in ("sort", "filter"):
        field = args["field"]
        if field not in cols:
            raise ValueError
        if op == "sort":
            rows.sort(
                key=lambda r: (r[field] is None, isinstance(r[field], str), r[field]), reverse=args["descending"]
            )
        else:
            value = args["value"]
            rows = [r for r in rows if r[field] == value and isinstance(r[field], bool) == isinstance(value, bool)]
    elif op not in ("convert", "merge"):
        raise ValueError
    return _output(args["output"], cols, rows)
