"""Convert a saved chat reply to a Word document without model or executor calls."""

import re
from io import BytesIO

from docx import Document
from docx.oxml.ns import qn

HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+)$")
LIST_ITEM = re.compile(r"^\s*(?:([-+*])|(\d+[.)]))\s+(.+)$")
TABLE_RULE = re.compile(r":?-{3,}:?")
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
WORD_REQUEST = re.compile(
    r"(?:生成|导出|交付|输出|制作|创建|保存为|转成|下载|给我)[^。！？\n]{0,24}(?:\bword\b|\bdocx\b)"
    r"|(?:\bword\b|\bdocx\b)\s*(?:格式|版|文档|文件)"
    r"|\b(?:write|create|generate|export|deliver|save|provide)\b[^.!?\n]{0,100}\b(?:word document|docx)\b",
    re.IGNORECASE | re.ASCII,
)
ATTACHMENT_PREFIX = re.compile(
    r"\A(?:(?:\[Attachment: [^\n]*\n[\s\S]*?\n\[/Attachment\]|\[Image: [^\n]*\])\s*)+"
)


def requests_word(content: str) -> bool:
    return bool(WORD_REQUEST.search(ATTACHMENT_PREFIX.sub("", content, count=1)))


def word_delivery_link(conversation_id: str, message_id: str) -> str:
    return f"\n\n[下载 Word 文档](/api/v1/conversations/{conversation_id}/messages/{message_id}/word)"


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def export_reply_as_word(content: str) -> bytes:
    document = Document()
    for style in document.styles:
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        fonts.attrib.pop(qn("w:eastAsiaTheme"), None)
        fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    lines = INVALID_XML.sub("", content).splitlines()
    index = 0
    fence = ""
    while index < len(lines):
        line = lines[index]
        index += 1
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker and not fence:
            fence = marker[1]
            continue
        if fence:
            if re.fullmatch(rf"\s{{0,3}}{re.escape(fence[0])}{{{len(fence)},}}\s*", line):
                fence = ""
            else:
                document.add_paragraph().add_run(line).font.name = "Consolas"
            continue
        if not line.strip():
            continue
        if "|" in line and index < len(lines):
            header = _cells(line)
            rules = _cells(lines[index])
            if len(header) == len(rules) and all(TABLE_RULE.fullmatch(rule) for rule in rules):
                index += 1
                table = document.add_table(rows=0, cols=len(header), style="Table Grid")
                for cell, value in zip(table.add_row().cells, header, strict=True):
                    cell.paragraphs[0].add_run(value).bold = True
                while index < len(lines) and "|" in lines[index]:
                    values = _cells(lines[index])
                    if len(values) != len(header):
                        break
                    for cell, value in zip(table.add_row().cells, values, strict=True):
                        cell.text = value
                    index += 1
                continue
        heading = HEADING.match(line)
        item = LIST_ITEM.match(line)
        if heading:
            document.add_heading(heading[2], level=len(heading[1]))
        elif item:
            document.add_paragraph(item[3], style="List Bullet" if item[1] else "List Number")
        else:
            document.add_paragraph(line)
    output = BytesIO()
    document.save(output)
    return output.getvalue()
