"""Office extraction adapted from Octop 3935f843.

Copyright (c) 2026 Octop. See docs/features/knowledge/office-knowledge-import.md
for the MIT license.
"""

import html
import posixpath
import re
import struct
from collections.abc import Iterable, Iterator
from functools import partial
from importlib import import_module
from io import BytesIO
from zipfile import ZipFile

from lxml.etree import _Element
from lxml.etree import fromstring as xml_fromstring

_load_ns = partial(import_module, "docx.oxml.ns")
_load_docx = partial(import_module, "docx")
_load_openpyxl = partial(import_module, "openpyxl")
_load_xlrd = partial(import_module, "xlrd")
_load_pptx = partial(import_module, "pptx")
_load_olefile = partial(import_module, "olefile")


_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_MAX_EXPANDED_BYTES = 32 * 1024 * 1024
_MAX_CELLS = 250_000


class OfficeSizeLimitExceeded(ValueError):
    """Office 包解压后超过体积上限。

    单独一个异常类型，因为这是**体积问题**不是格式问题——
    对外的状态码不一样（413 而不是 422）。
    """


def extract_office(suffix: str, data: bytes) -> str:
    if suffix == ".ppt":
        return _parse_ppt(data)
    if suffix == ".xls":
        return _parse_xls(data)
    stream = BytesIO(data)
    with ZipFile(stream) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > _MAX_EXPANDED_BYTES:
            raise OfficeSizeLimitExceeded("Office archive exceeds the expanded size limit")
    stream.seek(0)
    if suffix == ".docx":
        return _parse_docx(stream)
    if suffix == ".xlsx":
        return _parse_xlsx(stream)
    if suffix == ".pptx":
        return _parse_pptx(stream)
    raise ValueError(f"Unsupported Office suffix: {suffix}")


def _paragraph_text(element: _Element) -> str:
    """一个 `w:p` 的纯文本。

    空段落返回空串（不是 None）——调用方靠它判断要不要保留这一行。
    文本可能散在多个 `w:r`（run）里，所以要把 `w:t` 全部拼起来。

    `mc:Fallback` 里的文字要跳过：AlternateContent 会同时带上 Choice 与
    Fallback 两份**同样的**内容，不去重就会在抽取结果里出现两次。
    """
    qn = _load_ns().qn

    parts: list[str] = []
    for node in element.iter(qn("w:t")):
        if next(node.iterancestors(_FALLBACK), None) is not None:
            continue
        parts.append(node.text or "")
    return "".join(parts)


_ALT_CHUNK_MAX_DEPTH = 4


def _decode_bytes(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def _html_text(text: str) -> str:
    without_scripts = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", " ", without_scripts))


def _rtf_text(text: str) -> str:
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", text)
    return text.replace("{", " ").replace("}", " ")


def _parse_alt_chunk(data: bytes, suffix: str, *, depth: int) -> str:
    """按 altChunk 目标部件的扩展名抽文本（外部链接已被调用方拒绝）。"""
    if depth > _ALT_CHUNK_MAX_DEPTH:
        return ""
    if suffix in {".html", ".htm"}:
        return _html_text(_decode_bytes(data))
    if suffix in {".txt", ".csv", ".log", ".md"}:
        return _decode_bytes(data)
    if suffix == ".rtf":
        return _rtf_text(_decode_bytes(data))
    if suffix == ".docx":
        return _parse_docx(BytesIO(data), depth=depth)
    if suffix == ".xlsx":
        return _parse_xlsx(BytesIO(data))
    if suffix == ".pptx":
        return _parse_pptx(BytesIO(data))
    if suffix == ".xls":
        return _parse_xls(data)
    return ""


def _docx_alt_chunk_parts(payload: bytes) -> dict[str, tuple[str, bytes]]:
    """读取 word/_rels/document.xml.rels 中**包内**的 altChunk 目标部件。

    TargetMode=External 一律跳过：那会指向本地文件或网络 URL，解析器不能去取。
    """
    parts: dict[str, tuple[str, bytes]] = {}
    with ZipFile(BytesIO(payload)) as archive:
        try:
            rels_xml = archive.read("word/_rels/document.xml.rels")
        except KeyError:
            return parts
        try:
            root = xml_fromstring(rels_xml)
        except Exception:
            return parts
        for rel in root:
            rel_id = rel.get("Id")
            target = rel.get("Target")
            if not rel_id or not target or rel.get("TargetMode") == "External":
                continue
            target = target.replace("\\", "/")
            if target.startswith("/"):
                path = target.lstrip("/")
            else:
                path = posixpath.normpath(posixpath.join("word", target))
            if path.startswith("../") or "/../" in path or path.startswith(".."):
                continue
            try:
                parts[rel_id] = (path, archive.read(path))
            except KeyError:
                continue
    return parts


def _parse_docx(stream: BytesIO, *, depth: int = 0) -> str:
    Document = _load_docx().Document
    qn = _load_ns().qn

    stream.seek(0)
    payload = stream.read()
    stream.seek(0)
    document = Document(stream)
    alt_parts = _docx_alt_chunk_parts(payload)
    lines: list[str] = []

    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            text = _paragraph_text(child)
            if text:
                lines.append(text)
        elif child.tag == qn("w:altChunk"):
            rel_id = child.get(qn("r:id"))
            part = alt_parts.get(rel_id or "")
            if part is None:
                continue
            path, data = part
            text = _parse_alt_chunk(data, posixpath.splitext(path)[1].lower(), depth=depth + 1).strip()
            if text:
                lines.append(text)
        elif child.tag == qn("w:tbl"):
            # 表格按**行**保留：行内单元格用制表符分隔（与 xlsx 的行格式一致）。
            # 逐个单元格单独成行会把「指标 / 数值」这种对应关系拆散——
            # 抽出来的文本看着像两个互不相干的段落。
            for row in child.iter(qn("w:tr")):
                cells: list[str] = []
                for cell in row.iterchildren(qn("w:tc")):
                    cell_text = "\n".join(
                        text for text in (_paragraph_text(p) for p in cell.iterchildren(qn("w:p"))) if text
                    )
                    cells.append(cell_text.replace("\n", " "))
                if any(cells):
                    lines.append("\t".join(cells))

    return "\n".join(lines)


def _stringify_cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).replace("\t", " ").replace("\n", " ").strip()


def _sheet_text(title: str, rows: Iterable[Iterable[object]]) -> str:
    lines = [f"# {title}"]
    for raw in rows:
        cells = [_stringify_cell(cell) for cell in raw]
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            lines.append("\t".join(cells))
    return "\n".join(lines) if len(lines) > 1 else ""


def _parse_xlsx(stream: BytesIO) -> str:
    load_workbook = _load_openpyxl().load_workbook

    workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    remaining_cells = _MAX_CELLS
    parts: list[str] = []

    def bounded_rows(rows: Iterable[tuple[object, ...]]) -> Iterator[tuple[object, ...]]:
        nonlocal remaining_cells
        for row in rows:
            remaining_cells -= max(1, len(row))
            if remaining_cells < 0:
                raise ValueError("Workbook exceeds the cell limit")
            yield row

    try:
        for sheet in workbook.worksheets:
            # Ignore stale dimensions and charge gaps against the traversal budget.
            sheet.reset_dimensions()
            text = _sheet_text(sheet.title, bounded_rows(sheet.iter_rows(values_only=True)))
            if text:
                parts.append(text)
        return "\n\n".join(parts)
    finally:
        workbook.close()


def _parse_xls(data: bytes) -> str:
    """旧版 Excel（BIFF/OLE）。只读单元格文本，不计算公式。"""
    xlrd = _load_xlrd()

    workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
    remaining_cells = _MAX_CELLS
    parts: list[str] = []
    try:
        for sheet in workbook.sheets():
            lines: list[str] = []
            for row_index in range(sheet.nrows):
                remaining_cells -= max(1, sheet.ncols)
                if remaining_cells < 0:
                    raise ValueError("Workbook exceeds the cell limit")
                cells = [_stringify_cell(sheet.cell_value(row_index, col)) for col in range(sheet.ncols)]
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    lines.append("\t".join(cells))
            if lines:
                parts.append("\n".join([f"# {sheet.name}", *lines]))
    finally:
        workbook.release_resources()
    return "\n\n".join(parts)


def _parse_pptx(stream: BytesIO) -> str:
    Presentation = _load_pptx().Presentation

    presentation = Presentation(stream)
    slides: list[str] = []
    for number, slide in enumerate(presentation.slides, start=1):
        lines = [f"# Slide {number}"]
        for shape in slide.shapes:
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [_stringify_cell(cell.text) for cell in row.cells]
                    if any(cells):
                        lines.append("\t".join(cells))
            elif getattr(shape, "has_text_frame", False):
                text = shape.text.strip()
                if text:
                    lines.append(text)
        if len(lines) > 1:
            slides.append("\n".join(lines))
    return "\n\n".join(slides)


_PPT_TEXT_CHARS_ATOM = 4000
_PPT_TEXT_BYTES_ATOM = 4008
_PPT_MAX_RECORD_DEPTH = 64
_PPT_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _clean_ppt_text(text: str) -> str:
    text = _PPT_CONTROLS.sub("", text).replace("\r", "\n")
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def _decode_ppt_bytes(payload: bytes) -> str:
    for encoding in ("utf-8", "gb18030", "cp1252"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    return payload.decode("cp1252", errors="replace")


def _ppt_record_text(data: bytes, *, depth: int = 0) -> list[str]:
    """Walk PowerPoint binary records and return their text atoms.

    The 97-2003 format stores text inside nested records in the ``PowerPoint
    Document`` OLE stream. Containers have record version ``0xF``; their
    payload is another record sequence rather than text itself.
    """
    if depth > _PPT_MAX_RECORD_DEPTH:
        raise ValueError("PowerPoint record nesting exceeds the limit")
    parts: list[str] = []
    offset = 0
    while offset + 8 <= len(data):
        version_and_instance, record_type, length = struct.unpack_from("<HHI", data, offset)
        offset += 8
        end = offset + length
        if end > len(data):
            raise ValueError("PowerPoint record exceeds its stream")
        payload = data[offset:end]
        record_version = version_and_instance & 0xF
        if record_type == _PPT_TEXT_CHARS_ATOM:
            if length % 2:
                raise ValueError("PowerPoint Unicode text record has an odd length")
            text = _clean_ppt_text(payload.decode("utf-16-le"))
            if text:
                parts.append(text)
        elif record_type == _PPT_TEXT_BYTES_ATOM:
            text = _clean_ppt_text(_decode_ppt_bytes(payload))
            if text:
                parts.append(text)
        elif record_version == 0xF:
            parts.extend(_ppt_record_text(payload, depth=depth + 1))
        offset = end
    if offset != len(data) and any(data[offset:]):
        raise ValueError("PowerPoint stream ends with an incomplete record")
    return parts


def _parse_ppt(data: bytes) -> str:
    olefile = _load_olefile()

    with olefile.OleFileIO(BytesIO(data)) as document:
        stream_name = "PowerPoint Document"
        if not document.exists(stream_name):
            raise ValueError("PowerPoint Document stream is missing")
        stream = document.openstream(stream_name).read(_MAX_EXPANDED_BYTES + 1)
    if len(stream) > _MAX_EXPANDED_BYTES:
        raise OfficeSizeLimitExceeded("PowerPoint stream exceeds the size limit")
    return "\n\n".join(_ppt_record_text(stream))
