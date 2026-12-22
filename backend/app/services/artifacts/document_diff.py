"""章节级文档变更说明（当前支持 .docx）。

不追求逐字 diff：交付说明只需要「第 2 章删了 2 句、第 3 章新增了表格」这种
人能读的摘要。按标题把正文切成章节后，用 difflib 统计块级增删。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import partial
from importlib import import_module
from io import BytesIO
from typing import Any

_load_docx = partial(import_module, "docx")
_load_ns = partial(import_module, "docx.oxml.ns")
_load_table = partial(import_module, "docx.table")
_load_paragraph = partial(import_module, "docx.text.paragraph")


_MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_CHAPTER_HEADING = re.compile(r"^第[0-9一二三四五六七八九十百千]+[章节篇部分]\s*.*$")
_HEADING_STYLE = re.compile(r"^Heading\s+(\d)$", re.IGNORECASE)


def _heading_level(style_name: str, text: str) -> tuple[int, str] | None:
    value = text.strip()
    if not value:
        return None
    match = _HEADING_STYLE.match(style_name or "")
    if match:
        return int(match.group(1)), value
    if (style_name or "").lower() == "title":
        return 1, value
    markdown = _MARKDOWN_HEADING.match(value)
    if markdown:
        return len(markdown.group(1)), markdown.group(2).strip()
    if _CHAPTER_HEADING.match(value):
        return 1, value
    return None


def _docx_sections(data: bytes) -> dict[str, list[tuple[str, str]]]:
    try:
        Document = _load_docx().Document
        qn = _load_ns().qn
        Table = _load_table().Table
        Paragraph = _load_paragraph().Paragraph
    except ImportError as exc:  # pragma: no cover - 取决于部署环境
        raise RuntimeError("服务端未安装 python-docx，无法比较 .docx") from exc

    document = Document(BytesIO(data))
    sections: dict[str, list[tuple[str, str]]] = {}
    stack: list[tuple[int, str]] = []

    def current_key() -> str:
        return " > ".join(title for _, title in stack) or "(正文)"

    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            heading = _heading_level(getattr(paragraph.style, "name", "") or "", paragraph.text)
            if heading is not None:
                level, title = heading
                stack[:] = [(lvl, name) for lvl, name in stack if lvl < level]
                stack.append((level, title))
                sections.setdefault(current_key(), []).append(("heading", title))
                continue
            text = paragraph.text.strip()
            if text:
                sections.setdefault(current_key(), []).append(("text", text))
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            rows = [
                "\t".join(" ".join(cell.text.split()) for cell in row.cells)
                for row in table.rows
            ]
            text = "\n".join(rows).strip()
            if text:
                sections.setdefault(current_key(), []).append(("table", text))
    return sections


def _section_summary(old_blocks: list[tuple[str, str]], new_blocks: list[tuple[str, str]]) -> dict[str, Any]:
    matcher = SequenceMatcher(a=old_blocks, b=new_blocks, autojunk=False)
    added = removed = added_tables = removed_tables = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in {"replace", "delete"}:
            for kind, _text in old_blocks[i1:i2]:
                if kind == "table":
                    removed_tables += 1
                elif kind != "heading":
                    removed += 1
        if tag in {"replace", "insert"}:
            for kind, _text in new_blocks[j1:j2]:
                if kind == "table":
                    added_tables += 1
                elif kind != "heading":
                    added += 1
    if not old_blocks:
        change = "added"
        summary = "新增章节"
    elif not new_blocks:
        change = "removed"
        summary = "删除章节"
    elif old_blocks == new_blocks:
        change = "unchanged"
        summary = "无变化"
    else:
        change = "changed"
        parts: list[str] = []
        if removed:
            parts.append(f"删除 {removed} 段")
        if added:
            parts.append(f"新增 {added} 段")
        if removed_tables:
            parts.append(f"删除 {removed_tables} 个表格")
        if added_tables:
            parts.append(f"新增 {added_tables} 个表格")
        summary = "，".join(parts) or "内容调整"
    return {
        "change": change,
        "added": added,
        "removed": removed,
        "added_tables": added_tables,
        "removed_tables": removed_tables,
        "summary": summary,
    }


def section_diff(old_docx: bytes, new_docx: bytes) -> list[dict[str, Any]]:
    """比较两份 .docx，返回按章节聚合的变更清单。"""
    old_sections = _docx_sections(old_docx)
    new_sections = _docx_sections(new_docx)
    order = list(dict.fromkeys([*old_sections, *new_sections]))
    changes: list[dict[str, Any]] = []
    for section in order:
        old_blocks = old_sections.get(section, [])
        new_blocks = new_sections.get(section, [])
        if old_blocks == new_blocks:
            continue
        changes.append({"section": section, **_section_summary(old_blocks, new_blocks)})
    return changes
