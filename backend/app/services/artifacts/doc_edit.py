# 本文件移植自 Octop（MIT License, Copyright (c) Octop contributors），
# 原始路径：src/octop/infra/utils/doc_edit.py
"""二进制文档 ↔ Markdown 转换器（当前只支持 .docx）。

用途：把「产物」在服务端渲染成 Markdown，交给前端的 Monaco 编辑；编辑结果再
转换回二进制格式写回产物。转换器本体是**纯函数**——不碰 FastAPI、不碰数据库，
也不抛平台的业务异常；失败怎么变成 HTTP 状态码由调用方（API 层）自己决定。

保留的格式：标题（Title / Heading 1-6）、粗体、斜体、行内代码、无序列表、
有序列表、管道表格、引用块、围栏代码块。

简化或丢弃的格式（**上游既定取舍**，不是缺陷）：字体颜色与字号等字符样式、
图片、页面布局（页边距 / 分节 / 页眉页脚）、超链接的 URL（只保留显示文本）、
表格样式（统一按 Table Grid 处理）。围栏代码块在 docx→Markdown 方向会降级成
行内代码——等宽字体段落逐行输出，不还原成 ``` 围栏。

可选依赖：**python-docx**。后端进程没装它时本模块依然可以 import，
`docx_available()` 返回 False，`get_doc_converter("a.docx")` 返回 None
（表示「不可编辑 / 不可预览」），而不是抛异常——整个后端不能因为一个可选
依赖缺失而起不来。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from importlib.util import find_spec
from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Protocol

_load_pptx = partial(import_module, "pptx")
_load_shapes = partial(import_module, "pptx.enum.shapes")
_load_docx = partial(import_module, "docx")
_load_ns = partial(import_module, "docx.oxml.ns")
_load_table = partial(import_module, "docx.table")
_load_paragraph = partial(import_module, "docx.text.paragraph")


if TYPE_CHECKING:
    from docx.table import Table
    from docx.text.paragraph import Paragraph

_MONOSPACE_FONTS = frozenset({"consolas", "courier new", "menlo", "monospace"})

_HEADING_STYLE_RE = re.compile(r"Heading (\d)", re.IGNORECASE)
_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_BULLET_LINE_RE = re.compile(r"^([-*+])\s+(.+)$")
_ORDERED_LINE_RE = re.compile(r"^(\d+)\.\s+(.+)$")
_QUOTE_LINE_RE = re.compile(r"^>\s?(.*)$")
_FENCE_LINE_RE = re.compile(r"^\s*```")
_HORIZONTAL_RULE_RE = re.compile(r"^ {0,3}([-*_]){3,}\s*$")
_PIPE_LINE_RE = re.compile(r"^\s*\|.*\|\s*$")
_SEPARATOR_CELL_RE = re.compile(r":?-+:?")
_INLINE_RE = re.compile(r"(\*\*.+?\*\*|\*.+?\*|`[^`]*`|\[([^\]]*)\]\([^)]*\))")


class DocConversionError(Exception):
    """文档转换失败。

    单独一个异常类型，因为它**不是**平台异常——API 层要不要把它变成 422
    是调用方的事，转换器本体不替平台做决定。
    """


def _detect_docx() -> bool:
    """探测 python-docx 是否装得上。

    用 `find_spec` 而不是直接 import：探测要便宜，而且不能因为 lxml 之类的
    传递依赖出问题就把整个后端进程拖下水。
    """
    try:
        return find_spec("docx") is not None
    except (ImportError, ValueError):  # pragma: no cover - 取决于部署环境
        return False


# 装没装 python-docx 在进程生命周期内不变（改依赖要重启后端），所以缓存一次。
_DOCX_AVAILABLE = _detect_docx()


def docx_available() -> bool:
    """python-docx 是否可用（装在**后端进程**里才有）。

    集成方用它决定要不要暴露 .docx 的预览 / 编辑入口——Office 能力在 executor
    容器镜像里，后端进程本身默认没有这个依赖。
    """
    return _DOCX_AVAILABLE


def _detect_pptx() -> bool:
    try:
        return find_spec("pptx") is not None
    except (ImportError, ValueError):  # pragma: no cover - 取决于部署环境
        return False


_PPTX_AVAILABLE = _detect_pptx()


def pptx_available() -> bool:
    """python-pptx 是否可用；只用于 .pptx 的只读预览。"""
    return _PPTX_AVAILABLE


def _always_available() -> bool:
    """默认的可用性判断：没有可选依赖的转换器永远可用。"""
    return True


@dataclass(frozen=True)
class DocConverter:
    """已注册的「文档 ↔ Markdown」转换器。

    `extensions` 是这个转换器负责的扩展名集合（小写，不含点）。
    `available` 用来声明该转换器的可选依赖是否就绪——不满足时这个转换器
    视为「不支持」，`get_doc_converter` 会返回 None。
    """

    extensions: tuple[str, ...]
    language: str
    to_markdown: Callable[[bytes], str]
    from_markdown: Callable[[str], bytes]
    available: Callable[[], bool] = _always_available


class DocConverterProtocol(Protocol):
    """`register_doc_converter` 接受的类形状。"""

    @staticmethod
    def to_markdown(data: bytes) -> str: ...

    @staticmethod
    def from_markdown(markdown: str) -> bytes: ...


_CONVERTERS: dict[str, DocConverter] = {}


def register_doc_converter(
    *,
    extensions: tuple[str, ...],
    language: str = "markdown",
    available: Callable[[], bool] | None = None,
) -> Callable[[type[DocConverterProtocol]], type[DocConverterProtocol]]:
    """注册一个转换器类（类装饰器）。

    被装饰的类要提供静态方法 `to_markdown(bytes) -> str` 与
    `from_markdown(str) -> bytes`；`available` 声明可选依赖是否就绪
    （例如 .docx 依赖 python-docx）。

    扩展名统一转小写——调用方传 ".DOCX" 或 "docx" 结果一样。
    """

    def decorate(cls: type[DocConverterProtocol]) -> type[DocConverterProtocol]:
        converter = DocConverter(
            extensions=tuple(ext.lower().lstrip(".") for ext in extensions),
            language=language,
            to_markdown=cls.to_markdown,
            from_markdown=cls.from_markdown,
            available=available or _always_available,
        )
        for ext in converter.extensions:
            _CONVERTERS[ext] = converter
        return cls

    return decorate


def get_doc_converter(path: str) -> DocConverter | None:
    """按扩展名找转换器；没有登记、或者依赖缺失时返回 None。

    返回 None 而不是抛异常——调用方拿到 None 就知道「这个文件不可编辑 /
    不可预览」，不需要区分「格式不认识」和「依赖没装」。
    """
    converter = _CONVERTERS.get(_extension_of(path))
    if converter is None or not converter.available():
        return None
    return converter


def is_editable_doc(path: str) -> bool:
    """该路径有没有**当前可用**的转换器。"""
    return get_doc_converter(path) is not None


def editable_doc_extensions() -> list[str]:
    """已登记的扩展名（排序、小写）——不管依赖是否就绪。"""
    return sorted(_CONVERTERS)


def supported_extensions() -> list[str]:
    """当前**可用**（依赖已就绪）的扩展名。

    集成方拿它决定要不要暴露预览入口：后端没装 python-docx 时这里就没有
    "docx"。
    """
    return sorted(ext for ext, converter in _CONVERTERS.items() if converter.available())


def _extension_of(path: str) -> str:
    """取扩展名（小写，不含点）；没有扩展名返回空串。"""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    dot = name.rfind(".")
    return name[dot + 1 :].lower() if dot >= 0 else ""


def preview_markdown(data: bytes, filename: str) -> str | None:
    """把产物字节转成可预览的 Markdown。

    - 扩展名没登记转换器 → 返回 None（不支持预览）
    - 转换器依赖缺失（没装 python-docx）→ 返回 None
    - 文件本身损坏 → 抛 `DocConversionError`（调用方决定怎么报错）

    空文件（0 字节或只有空白）转成空字符串——工作区里「新建空文件」很常见，
    不该当成损坏文件。
    """
    converter = get_doc_converter(filename)
    if converter is None:
        return None
    try:
        return converter.to_markdown(data)
    except DocConversionError:
        raise
    except Exception as exc:
        raise DocConversionError(f"无法把 {filename!r} 解析为 Markdown：{exc}") from exc


def markdown_to_document(markdown: str, filename: str) -> bytes | None:
    """把 Markdown 转回二进制文档。

    不支持的格式返回 None；转换失败抛 `DocConversionError`。
    """
    converter = get_doc_converter(filename)
    if converter is None:
        return None
    try:
        return converter.from_markdown(markdown)
    except DocConversionError:
        raise
    except Exception as exc:
        raise DocConversionError(f"无法把 Markdown 写成 {filename!r}：{exc}") from exc


def is_previewable(filename: str) -> bool:
    """该产物能不能预览成 Markdown。"""
    return get_doc_converter(filename) is not None


# --- docx 转换器 ---------------------------------------------------------


@register_doc_converter(extensions=("docx",), available=docx_available)
class DocxDocConverter:
    """`.docx` ↔ Markdown。"""

    @staticmethod
    def to_markdown(data: bytes) -> str:
        # 0 字节（或只有空白）的文件是工作区里新建文件的常见结果；当成空文档
        # 处理，而不是在解析 ZIP 包时炸掉。回写时才会存成真正的 docx。
        if not data.strip():
            return ""
        api = _load_docx()
        document = api.Document(BytesIO(data))
        parts: list[str] = []
        for child in document.element.body.iterchildren():
            if child.tag == api.qn("w:p"):
                parts.append(_paragraph_to_markdown(api.Paragraph(child, document)))
            elif child.tag == api.qn("w:tbl"):
                parts.append(_table_to_markdown(api.Table(child, document)))
        return "\n".join(part for part in parts if part)

    @staticmethod
    def from_markdown(markdown: str) -> bytes:
        api = _load_docx()
        document = api.Document()
        _add_markdown_blocks(document, markdown)
        buffer = BytesIO()
        document.save(buffer)
        return buffer.getvalue()


@register_doc_converter(extensions=("pptx",), available=pptx_available)
class PptxDocConverter:
    """`.pptx` → Markdown（只读预览）。

    Markdown 回写不支持：删掉版式与母版会把「用模板出 PPT」的前提破坏掉，
    所以这里明确拒绝而不是生成一个丢版式的 pptx。
    """

    @staticmethod
    def to_markdown(data: bytes) -> str:
        if not data.strip():
            return ""
        Presentation = _load_pptx().Presentation
        MSO_SHAPE_TYPE = _load_shapes().MSO_SHAPE_TYPE

        presentation = Presentation(BytesIO(data))
        slides: list[str] = []
        for number, slide in enumerate(presentation.slides, start=1):
            lines = [f"## Slide {number}"]
            for shape in slide.shapes:
                if getattr(shape, "has_table", False):
                    table = _table_to_markdown(shape.table)
                    if table:
                        lines.append(table)
                elif getattr(shape, "has_text_frame", False):
                    for paragraph in shape.text_frame.paragraphs:
                        text = "".join(run.text or "" for run in paragraph.runs).strip()
                        if not text:
                            continue
                        if getattr(shape, "is_placeholder", False) and paragraph.level == 0:
                            is_title = False
                            with suppress(Exception):
                                PP_PLACEHOLDER = _load_shapes().PP_PLACEHOLDER

                                is_title = shape.placeholder_format.type in {
                                    PP_PLACEHOLDER.TITLE,
                                    PP_PLACEHOLDER.CENTER_TITLE,
                                }
                            lines.append(("### " if is_title else "") + text)
                        else:
                            lines.append(("  " * paragraph.level) + ("- " if paragraph.level else "") + text)
                elif getattr(shape, "has_chart", False):
                    lines.append("[图表]")
                elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    lines.append(f"![图片]({shape.name})")
            slides.append("\n".join(lines))
        return "\n\n".join(slides)

    @staticmethod
    def from_markdown(markdown: str) -> bytes:
        raise DocConversionError(".pptx 仅支持只读预览，不支持 Markdown 回写")


def _load_docx() -> Any:
    """延迟导入 python-docx。

    单独抽出来是为了让「依赖缺失」和「文件损坏」都收敛成 `DocConversionError`，
    不让 ImportError 直接冒到 API 层。
    """
    try:
        Document = _load_docx().Document
        qn = _load_ns().qn
        Table = _load_table().Table
        Paragraph = _load_paragraph().Paragraph
    except ImportError as exc:  # pragma: no cover - 取决于部署环境
        raise DocConversionError("后端进程未安装 python-docx，无法转换 .docx") from exc
    return SimpleNamespace(Document=Document, qn=qn, Table=Table, Paragraph=Paragraph)


def _paragraph_to_markdown(paragraph: Paragraph) -> str:
    """一个段落 → 一行 Markdown。"""
    text = _render_paragraph(paragraph)
    prefix = _style_prefix(paragraph)
    if not text and not prefix:
        return ""
    return f"{prefix}{text}"


def _style_prefix(paragraph: Paragraph) -> str:
    """按段落样式给出 Markdown 前缀（标题 / 列表 / 引用）。"""
    style = getattr(paragraph.style, "name", None) or ""
    if style == "Title":
        return "# "
    match = _HEADING_STYLE_RE.match(style)
    if match:
        level = int(match.group(1))
        if 1 <= level <= 6:
            return "#" * level + " "
    if style == "List Bullet":
        return "- "
    if style == "List Number":
        return "1. "
    if style in ("Quote", "Intense Quote"):
        return "> "
    return ""


def _render_paragraph(paragraph: Paragraph) -> str:
    """渲染段落里的 run（粗体 / 斜体 / 等宽）。"""
    parts: list[str] = []
    for run in paragraph.runs:
        text = run.text or ""
        if not text:
            continue
        font_name = (getattr(run.font, "name", None) or "").strip().lower()
        if run.bold:
            parts.append(f"**{text}**")
        elif run.italic:
            parts.append(f"*{text}*")
        elif font_name in _MONOSPACE_FONTS:
            parts.append(f"`{text}`")
        else:
            parts.append(text)
    for link in getattr(paragraph, "hyperlinks", None) or []:
        if link.text:
            parts.append(link.text)
    return "".join(parts)


def _table_to_markdown(table: Table) -> str:
    """表格 → 管道表格（第一行当表头）。"""
    rows = [[_cell_text(cell) for cell in row.cells] for row in table.rows]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    lines: list[str] = []
    header = _pad_row(rows[0], width)
    lines.append("| " + " | ".join(_escape_cell(cell) for cell in header) + " |")
    lines.append("| " + " | ".join("---" for _ in header) + " |")
    for row in rows[1:]:
        cells = _pad_row(row, width)
        lines.append("| " + " | ".join(_escape_cell(cell) for cell in cells) + " |")
    return "\n".join(lines)


def _pad_row(row: list[str], width: int) -> list[str]:
    """把一行补齐 / 截断到固定列数。"""
    return (row + [""] * width)[:width]


def _cell_text(cell: object) -> str:
    """单元格的纯文本（空白压成一个空格）。"""
    text = str(getattr(cell, "text", "") or "")
    return " ".join(text.split())


def _escape_cell(text: str) -> str:
    """转义表格单元格里的竖线。"""
    return text.replace("|", "\\|")


def _add_markdown_blocks(document: Any, markdown: str) -> None:
    """按行把 Markdown 写进 docx。"""
    lines = markdown.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if _FENCE_LINE_RE.match(line):
            index += 1
            block: list[str] = []
            while index < len(lines) and not _FENCE_LINE_RE.match(lines[index]):
                block.append(lines[index])
                index += 1
            index += 1  # 跳过收尾的围栏
            _add_code_block(document, block)
            continue
        if _HORIZONTAL_RULE_RE.match(line):
            index += 1
            continue
        heading = _HEADING_LINE_RE.match(line)
        if heading:
            paragraph = document.add_heading("", level=len(heading.group(1)))
            _apply_inline_runs(paragraph, heading.group(2))
            index += 1
            continue
        if _PIPE_LINE_RE.match(line):
            rows: list[str] = []
            while index < len(lines) and _PIPE_LINE_RE.match(lines[index]):
                rows.append(lines[index])
                index += 1
            _add_pipe_table(document, rows)
            continue
        bullet = _BULLET_LINE_RE.match(line)
        if bullet:
            paragraph = document.add_paragraph(style="List Bullet")
            _apply_inline_runs(paragraph, bullet.group(2))
            index += 1
            continue
        ordered = _ORDERED_LINE_RE.match(line)
        if ordered:
            paragraph = document.add_paragraph(style="List Number")
            _apply_inline_runs(paragraph, ordered.group(2))
            index += 1
            continue
        quote = _QUOTE_LINE_RE.match(line)
        if quote:
            paragraph = document.add_paragraph(style="Intense Quote")
            _apply_inline_runs(paragraph, quote.group(1))
            index += 1
            continue
        paragraph = document.add_paragraph()
        _apply_inline_runs(paragraph, line)
        index += 1


def _add_pipe_table(document: Any, lines: list[str]) -> None:
    """管道表格 → docx 表格（分隔行跳过）。"""
    parsed: list[list[str]] = []
    for raw in lines:
        cells = _parse_pipe_row(raw)
        if cells is None or _is_separator_row(cells):
            continue
        parsed.append(cells)
    if not parsed:
        return
    width = max(len(row) for row in parsed)
    table = document.add_table(rows=len(parsed), cols=width)
    with suppress(Exception):
        table.style = "Table Grid"
    for row_index, row in enumerate(parsed):
        for col_index, text in enumerate(_pad_row(row, width)):
            table.rows[row_index].cells[col_index].text = text


def _parse_pipe_row(raw: str) -> list[str] | None:
    """解析一行管道表格；不是管道行返回 None。"""
    line = raw.strip()
    if not line.startswith("|") or not line.endswith("|"):
        return None
    cells: list[str] = []
    current: list[str] = []
    for char in line[1:-1]:
        if char == "\\":
            current.append(char)
            continue
        if char == "|":
            cells.append("".join(current).strip().replace("\\|", "|"))
            current = []
        else:
            current.append(char)
    cells.append("".join(current).strip().replace("\\|", "|"))
    return cells


def _is_separator_row(cells: list[str]) -> bool:
    """是不是 `| --- | --- |` 这种分隔行。"""
    return bool(cells) and all(_SEPARATOR_CELL_RE.fullmatch(cell) for cell in cells)


def _add_code_block(document: Any, block: list[str]) -> None:
    """围栏代码块 → 等宽字体段落（上游取舍：docx 没有「代码块」这个概念）。"""
    for line in block:
        run = document.add_paragraph().add_run(line)
        run.font.name = "Consolas"


def _apply_inline_runs(paragraph: Paragraph, text: str) -> None:
    """把一行 Markdown 的行内标记写进段落。"""
    position = 0
    for match in _INLINE_RE.finditer(text):
        if match.start() > position:
            paragraph.add_run(text[position : match.start()])
        token = match.group(0)
        if token.startswith("**"):
            paragraph.add_run(token[2:-2]).bold = True
        elif token.startswith("`"):
            run = paragraph.add_run(token[1:-1])
            run.font.name = "Consolas"
        elif token.startswith("["):
            # 只留显示文本，URL 丢弃（上游既定取舍）。
            paragraph.add_run(match.group(2) or "")
        else:
            paragraph.add_run(token[1:-1]).italic = True
        position = match.end()
    if position < len(text):
        paragraph.add_run(text[position:])
