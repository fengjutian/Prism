#!/usr/bin/env python3
"""在镜像构建时生成 Office 模板（Word 模板 + PowerPoint 母版）。

为什么是脚本而不是提交二进制：

- 一个 .docx 在 PR 里是黑盒，没人能 diff 出"改了字号"还是"改了页边距"；
- 脚本是代码：字体、字号、页边距、章节骨架都在评审范围内；
- 平台不持有副本，也就不会有"镜像里的模板和仓库里的模板不一致"。

产物位置与 `backend/app/services/tooling/office/templates.py` 的常量一致，
技能正文引用的是同一批路径。三处（本脚本 / 该模块 / SKILL.md）由测试断言一致。

依赖：python-docx、python-pptx（都在执行器 Office 镜像里装好）。
用法：

    python3 build_templates.py --out /opt/oaos/templates
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 与后端常量保持一致的默认值（测试会断言两边相同）。
TEMPLATES_ROOT = "/opt/oaos/templates"

# 中文正文字体：镜像里装了 fonts-noto-cjk，渲染预览也用它，避免"设置成宋体、
# 容器里回落到别的字体"这种只能在截图里发现的问题。
CJK_FONT = "Noto Sans CJK SC"
LATIN_FONT = "Arial"

BODY_SIZE_PT = 10.5  # 五号
HEADING_SIZES_PT = {1: 18, 2: 14, 3: 12}
TITLE_SIZE_PT = 26

ACCENT_HEX = "1F4E79"  # 深蓝：正文标题与图表主色
DARK_HEX = "1F2933"
LIGHT_HEX = "EAF1F8"

DOCX_TEMPLATES = ("report", "proposal", "weekly", "minutes")
PPTX_TEMPLATES = ("corp-16x9",)


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------


def _style_rpr(style):
    """拿到（必要时创建）样式元素里的 w:rPr。"""
    rpr = style.element.find(_qn("w:rPr"))
    if rpr is None:
        rpr = _oxml("w:rPr")
        style.element.append(rpr)
    return rpr


def _qn(tag: str):
    from docx.oxml.ns import qn

    return qn(tag)


def _oxml(tag: str):
    from docx.oxml import OxmlElement

    return OxmlElement(tag)


def _set_style_fonts(
    style,
    *,
    size_pt: float | None = None,
    bold: bool | None = None,
    color_hex: str | None = None,
):
    """同时设置西文与东亚字体。

    只设 `style.font.name` 只写 `w:ascii` / `w:hAnsi`，中文会回落到默认字体——
    这是 python-docx 最常见的坑，模板必须在这里一次性设对。
    """
    style.font.name = LATIN_FONT
    if size_pt is not None:
        style.font.size = _pt(size_pt)
    if bold is not None:
        style.font.bold = bold
    if color_hex:
        from docx.shared import RGBColor

        style.font.color.rgb = RGBColor.from_string(color_hex)
    rpr = _style_rpr(style)
    rfonts = rpr.find(_qn("w:rFonts"))
    if rfonts is None:
        rfonts = _oxml("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(_qn("w:ascii"), LATIN_FONT)
    rfonts.set(_qn("w:hAnsi"), LATIN_FONT)
    rfonts.set(_qn("w:eastAsia"), CJK_FONT)
    rfonts.set(_qn("w:cs"), LATIN_FONT)


def _pt(value: float):
    from docx.shared import Pt

    return Pt(value)


def _paragraph_style(doc, name: str):
    """取段落样式；不存在就建一个（不同 python-docx 版本的默认模板略有差异）。"""
    from docx.enum.style import WD_STYLE_TYPE

    try:
        return doc.styles[name]
    except KeyError:
        return doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)


def _configure_docx_styles(doc) -> None:
    normal = doc.styles["Normal"]
    _set_style_fonts(normal, size_pt=BODY_SIZE_PT)
    normal.paragraph_format.line_spacing = 1.5
    normal.paragraph_format.space_after = _pt(6)

    title = _paragraph_style(doc, "Title")
    _set_style_fonts(title, size_pt=TITLE_SIZE_PT, bold=True, color_hex=ACCENT_HEX)
    title.paragraph_format.space_before = _pt(120)
    title.paragraph_format.space_after = _pt(12)

    for level, size in HEADING_SIZES_PT.items():
        heading = doc.styles[f"Heading {level}"]
        _set_style_fonts(heading, size_pt=size, bold=True, color_hex=ACCENT_HEX)
        heading.paragraph_format.space_before = _pt(12 if level == 1 else 8)
        heading.paragraph_format.space_after = _pt(6)
        # 标题不缩进、不首行缩进，中文标题最容易在这里歪掉
        heading.paragraph_format.first_line_indent = _pt(0)

    body = _paragraph_style(doc, "Body Text")
    _set_style_fonts(body, size_pt=BODY_SIZE_PT)
    body.paragraph_format.line_spacing = 1.5
    body.paragraph_format.space_after = _pt(6)
    body.paragraph_format.first_line_indent = _pt(0)

    meta = _paragraph_style(doc, "Cover Meta")
    _set_style_fonts(meta, size_pt=12, color_hex=DARK_HEX)
    meta.paragraph_format.space_before = _pt(4)


def _add_page_field(paragraph) -> None:
    """插入 PAGE 域：打开文档 / 渲染时会自动变成页码。"""
    run = paragraph.add_run()
    begin = _oxml("w:fldChar")
    begin.set(_qn("w:fldCharType"), "begin")
    instr = _oxml("w:instrText")
    instr.set(_qn("xml:space"), "preserve")
    instr.text = "PAGE"
    end = _oxml("w:fldChar")
    end.set(_qn("w:fldCharType"), "end")
    for node in (begin, instr, end):
        run._r.append(node)


def _configure_header_footer(doc) -> None:
    """页眉放标题占位符，页脚放居中页码。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    section = doc.sections[0]
    header = section.header.paragraphs[0]
    header.text = "{{header}}"
    header.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if header.runs:
        _set_style_fonts(header.style, size_pt=9, color_hex=DARK_HEX)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("第 ")
    _add_page_field(footer)
    footer.add_run(" 页")


def _add_cover(doc) -> None:
    """封面：标题 / 副标题 / 署名行，全部是占位符。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc.add_paragraph("{{title}}", style="Title")
    subtitle = doc.add_paragraph("{{subtitle}}", style="Cover Meta")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.LEFT
    doc.add_paragraph("")
    doc.add_paragraph("{{owner}}　|　{{date}}", style="Cover Meta")
    doc.add_page_break()


def _add_section(doc, title: str) -> None:
    """小节标题 + 一个空的正文段（模型在下面追加内容）。"""
    doc.add_heading(title, level=1)
    doc.add_paragraph("", style="Body Text")


def _build_weekly(doc) -> None:
    for title in ("本周完成", "关键数据", "问题与风险", "下周计划"):
        _add_section(doc, title)


def _build_minutes(doc) -> None:
    _add_section(doc, "议题")
    _add_section(doc, "结论")

    doc.add_heading("待办", level=1)
    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, ("事项", "责任人", "截止时间"), strict=True):
        cell.text = text
    doc.add_paragraph("", style="Body Text")

    _add_section(doc, "下次议程")


def build_docx(template_id: str, destination: Path) -> Path:
    from docx import Document

    doc = Document()
    _configure_docx_styles(doc)
    _configure_header_footer(doc)

    if template_id in {"report", "proposal"}:
        _add_cover(doc)
    elif template_id == "weekly":
        _build_weekly(doc)
    elif template_id == "minutes":
        _build_minutes(doc)
    else:  # pragma: no cover - 由调用方枚举保证
        raise ValueError(f"unknown docx template: {template_id}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    doc.save(destination)
    return destination


# ---------------------------------------------------------------------------
# PowerPoint
# ---------------------------------------------------------------------------


def _has_own_xfrm(shape) -> bool:
    """形状自己有没有 xfrm。

    `shape.width` 会**继承**母版上的值。若对没有自己 xfrm 的版式占位符也乘一遍比例，
    继承来的宽度会被二次放大（实测正文占位符放大到 16 英寸，超出 13.333 的画布）。
    """
    from pptx.oxml.ns import qn

    sp_pr = shape._element.find(qn("p:spPr"))
    return sp_pr is not None and sp_pr.find(qn("a:xfrm")) is not None


def _scale_to_16x9(presentation) -> None:
    """把 4:3 母版里的占位符按宽度比例拉到 16:9。

    只改 `slide_width` 不会移动占位符：版式还是按 10 英寸排的，右边会空出一大条。
    所以母版与每个版式的形状都要按 13.333/10 缩放左边距与宽度，高度不变。
    只处理**自己有 xfrm** 的形状，继承母版几何的版式占位符会跟着母版一起动。
    """
    from pptx.util import Inches

    ratio = 13.333 / 10.0
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)

    shapes = []
    for master in presentation.slide_masters:
        shapes.extend(master.shapes)
        for layout in master.slide_layouts:
            shapes.extend(layout.shapes)
    for shape in shapes:
        if not _has_own_xfrm(shape):
            continue
        left, width = shape.left, shape.width
        if left is None or width is None:
            continue
        shape.left = int(left * ratio)
        shape.width = int(width * ratio)


def _set_theme(presentation) -> None:
    """主题字体与配色：中文字体必须写进 `a:ea`，否则渲染回落。"""
    from lxml import etree
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.oxml.ns import qn as pptx_qn

    master_part = presentation.slide_masters[0].part
    theme_part = master_part.part_related_by(RT.THEME)
    root = etree.fromstring(theme_part.blob)

    def _first(tag: str):
        found = root.find(f".//{pptx_qn(tag)}")
        return found

    font_scheme = _first("a:fontScheme")
    if font_scheme is not None:
        font_scheme.set("name", "Corp")
        for tag, font in (("a:majorFont", "a:latin"), ("a:minorFont", "a:latin")):
            block = font_scheme.find(pptx_qn(tag))
            if block is None:
                continue
            latin = block.find(pptx_qn(font))
            if latin is not None:
                latin.set("typeface", LATIN_FONT)
            ea = block.find(pptx_qn("a:ea"))
            if ea is None:
                ea = etree.SubElement(block, pptx_qn("a:ea"))
            ea.set("typeface", CJK_FONT)

    scheme = _first("a:clrScheme")
    if scheme is not None:
        scheme.set("name", "Corp")
        colors = {
            "a:dk1": DARK_HEX,
            "a:lt1": "FFFFFF",
            "a:dk2": ACCENT_HEX,
            "a:lt2": LIGHT_HEX,
            "a:accent1": ACCENT_HEX,
        }
        for tag, hex_value in colors.items():
            node = scheme.find(pptx_qn(tag))
            if node is None:
                continue
            for child in list(node):
                node.remove(child)
            srgb = etree.SubElement(node, pptx_qn("a:srgbClr"))
            srgb.set("val", hex_value)

    theme_part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _describe_layouts(presentation) -> list[tuple[int, str]]:
    return [(index, layout.name) for index, layout in enumerate(presentation.slide_layouts)]


# 技能正文里允许使用的版式索引：其余索引在不同母版里不一致，写死会错位。
ALLOWED_LAYOUT_INDEXES = (0, 1, 2, 5, 6)


def build_pptx(template_id: str, destination: Path) -> Path:
    if template_id != "corp-16x9":  # pragma: no cover - 由调用方枚举保证
        raise ValueError(f"unknown pptx template: {template_id}")

    from pptx import Presentation

    presentation = Presentation()
    _scale_to_16x9(presentation)
    _set_theme(presentation)

    missing = [index for index in ALLOWED_LAYOUT_INDEXES if index >= len(presentation.slide_layouts)]
    if missing:
        raise RuntimeError(f"母版缺少技能正文要求的版式索引：{missing}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    presentation.save(destination)
    return destination


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def build_all(out_dir: Path) -> list[Path]:
    out_dir = Path(out_dir)
    written: list[Path] = []
    for template_id in DOCX_TEMPLATES:
        written.append(build_docx(template_id, out_dir / "docx" / f"{template_id}.docx"))
    for template_id in PPTX_TEMPLATES:
        written.append(build_pptx(template_id, out_dir / "pptx" / f"{template_id}.pptx"))
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成执行器镜像里的 Office 模板")
    parser.add_argument("--out", default=TEMPLATES_ROOT, help=f"输出目录（默认 {TEMPLATES_ROOT}）")
    args = parser.parse_args(argv)

    written = build_all(Path(args.out))
    for path in written:
        print(f"template: {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
