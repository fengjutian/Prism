"""Office extraction adapted from Octop 3935f843.

Copyright (c) 2026 Octop. See docs/features/office-knowledge-import.md
for the MIT license.
"""

from collections.abc import Iterable, Iterator
from io import BytesIO
from zipfile import ZipFile

_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_MAX_EXPANDED_BYTES = 32 * 1024 * 1024
_MAX_CELLS = 250_000


def extract_office(suffix: str, data: bytes) -> str:
    stream = BytesIO(data)
    with ZipFile(stream) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > _MAX_EXPANDED_BYTES:
            raise ValueError("Office archive exceeds the expanded size limit")
    stream.seek(0)
    return _parse_docx(stream) if suffix == ".docx" else _parse_xlsx(stream)


def _parse_docx(stream: BytesIO) -> str:
    from docx import Document
    from docx.oxml.ns import qn

    document = Document(stream)
    return "\n".join(
        element.text
        for element in document.element.body.iter(qn("w:p"))
        if next(element.iterancestors(_FALLBACK), None) is None
    )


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
    from openpyxl import load_workbook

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
