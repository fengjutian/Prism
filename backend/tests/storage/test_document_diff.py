"""章节级文档变更说明（.docx）。"""

from __future__ import annotations

from io import BytesIO

import docx
import pytest
from docx.document import Document as DocumentObject

from app.services.artifacts.document_diff import section_diff


def _docx() -> DocumentObject:
    document = docx.Document()
    document.add_heading("第一章 背景", level=1)
    document.add_paragraph("项目背景说明。")
    document.add_heading("第二章 预算", level=1)
    document.add_paragraph("预算冻结非必要支出。")
    document.add_paragraph("采购需要财务复核。")
    document.add_heading("第三章 计划", level=1)
    document.add_paragraph("按季度推进。")
    return document


def _bytes(document: DocumentObject) -> bytes:
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_section_diff_reports_per_section_added_removed_and_tables():
    old = _docx()
    new = _docx()
    # 第二章删一句、第三章加一张表
    paragraphs = new.paragraphs
    target = next(item for item in paragraphs if item.text == "采购需要财务复核。")
    target._element.getparent().remove(target._element)
    table = new.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "阶段"
    table.rows[0].cells[1].text = "时间"
    table.rows[1].cells[0].text = "试点"
    table.rows[1].cells[1].text = "Q1"

    changes = {item["section"]: item for item in section_diff(_bytes(old), _bytes(new))}

    budget = changes["第二章 预算"]
    assert budget["change"] == "changed"
    assert budget["removed"] == 1
    assert "删除 1 段" in budget["summary"]
    plan = changes["第三章 计划"]
    assert plan["added_tables"] == 1
    assert "新增 1 个表格" in plan["summary"]
    assert changes.get("第一章 背景") is None


def test_section_diff_reports_added_and_removed_sections():
    old = _docx()
    new = docx.Document()
    new.add_heading("新章节", level=1)
    new.add_paragraph("全新内容。")

    changes = {item["section"]: item for item in section_diff(_bytes(old), _bytes(new))}

    assert changes["第一章 背景"]["change"] == "removed"
    assert changes["新章节"]["change"] == "added"
    assert changes["新章节"]["summary"] == "新增章节"


def test_section_diff_rejects_broken_document():
    from zipfile import BadZipFile

    with pytest.raises(BadZipFile):
        section_diff(b"not a docx", b"also not a docx")
