"""Bounded structural checks for outputs with known extensions."""

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import PurePosixPath

OFFICE = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}
FORMATS = (*OFFICE, "pdf", "csv", "json", "html", "txt", "md")


def requested_files(text):
    names = []
    for part in re.split(r"[。；;\n]", text[:8000]):
        action = re.search(
            r"生成|导出|交付|创建|保存为|输出|写入|\b(?:create|export|generate|save as|deliver)\b", part, re.I
        )
        if not action or re.search(r"不要|无需|禁止|do not|don't", part[: action.start()], re.I):
            continue
        tail = part[action.end() :]
        for name in re.findall(r"([\w.-]+\.(?:" + "|".join(FORMATS) + r"))(?![a-z0-9])", tail, re.I):
            if name not in names:
                names.append(name)
    return names[:20]


def _xml(z, name):
    info = z.getinfo(name)
    if info.file_size > 4 * 1024 * 1024:
        raise ValueError
    data = z.read(info)
    if b"<!DOCTYPE" in data.upper() or b"\0" in data:
        raise ValueError
    return ET.fromstring(data)


def _office(path, kind):
    with zipfile.ZipFile(path) as z:
        if len(z.infolist()) > 2000:
            return False
        root = _xml(z, OFFICE[kind])
        if root.tag.split("}")[-1] != {"docx": "document", "xlsx": "workbook", "pptx": "presentation"}[kind]:
            return False
        if kind == "docx":
            return any(n.tag.split("}")[-1] == "t" and (n.text or "").strip() for n in root.iter())
        pattern = r"xl/worksheets/sheet\d+\.xml" if kind == "xlsx" else r"ppt/slides/slide\d+\.xml"
        for name in [n for n in z.namelist() if re.fullmatch(pattern, n)][:4]:
            if any(
                n.tag.split("}")[-1] in {"v", "t", "f"} and (n.text or "").strip() for n in _xml(z, name).iter()
            ):
                return True
        return False


def valid_content(path, name):
    kind = PurePosixPath(name).suffix.lower().lstrip(".")
    if kind not in FORMATS:
        return True
    try:
        if kind in OFFICE:
            return _office(path, kind)
        if kind == "pdf":
            with path.open("rb") as stream:
                head = stream.read(8192)
                stream.seek(max(0, path.stat().st_size - 2048))
                tail = stream.read()
            return (
                head.startswith(b"%PDF-")
                and b" obj" in head
                and b"startxref" in tail
                and tail.rstrip().endswith(b"%%EOF")
            )
        if path.stat().st_size > 8 * 1024 * 1024:
            return False
        text = path.read_text(encoding="utf-8-sig")
        if not text.strip() or "\0" in text:
            return False
        if kind == "json":
            return json.loads(text) not in (None, {}, [], "")
        if kind == "csv":
            rows = csv.reader(io.StringIO(text), strict=True)
            first = next(rows)
            return bool(first) and all(len(row) == len(first) for row in rows if row)
        if kind == "html":
            return bool(
                re.search(r"<(?:body|main|article|div|p|h1)\b", text, re.I) and re.sub("<[^>]+>", "", text).strip()
            )
        return True
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        zipfile.BadZipFile,
        ET.ParseError,
        csv.Error,
        StopIteration,
    ):
        return False
