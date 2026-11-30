"""文档解析：把上传的文件转成纯文本。

支持的范围刻意保守：

| 类型 | 处理方式 | 说明 |
|---|---|---|
| `.txt` / `.md` / `.csv` / `.log` | 解码 | 依次尝试 UTF-8、GBK、Latin-1 |
| `.html` / `.htm` | 去标签 | 正则去标签 + 反转义实体，够读正文 |
| `.pdf` | pypdf 抽取 | 扫描件抽不出文本会明确报错，而不是静默产出空文档 |
| `.docx` | 标准库解 zip + XML | 段落与表格；不需要 python-docx |
| `.xlsx` | 标准库解 zip + XML | 工作表与单元格；不需要 openpyxl |
| 其它 | 拒绝 | 415，不猜测 |

**为什么 docx/xlsx 用标准库而不是 python-docx / openpyxl**：
这两个格式都是「zip + XML」，用 `zipfile` + `xml.etree` 就能读出正文，
不引新依赖就不存在「依赖没装 → 功能不可用」的问题。代价是只支持
WordprocessingML / SpreadsheetML 的基本结构（段落、表格、单元格），
不还原样式、不算公式。

**安全约束**：**只解析、不执行**；大小上限由调用方（路由）按
`knowledge_max_upload_bytes` 检查。PDF 解析没有沙箱需求（纯 Python 解析库），
但仍限制文件大小，避免解压炸弹式的超大文档把进程拖死。
Office 文档额外防了 zip 炸弹：解压后的总大小与单个成员大小都有上限。
"""

from __future__ import annotations

import html
import io
import logging
import re
import xml.etree.ElementTree as ET
import zipfile

from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

_TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".log", ".rst"}
_HTML_SUFFIXES = {".html", ".htm"}
_PDF_SUFFIXES = {".pdf"}
_DOCX_SUFFIXES = {".docx"}
_XLSX_SUFFIXES = {".xlsx"}
# 旧版二进制格式（OLE 复合文档），不是 zip，解不了。给一句能照做的提示。
_LEGACY_OFFICE_SUFFIXES = {".doc", ".xls", ".ppt"}

# Office 文档解压后的总大小上限。zip 炸弹的特征是「压缩包很小、解压后很大」，
# 只看压缩包大小挡不住。
MAX_OFFICE_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
# 单个成员（如 word/document.xml）的上限。
MAX_OFFICE_MEMBER_BYTES = 16 * 1024 * 1024
# 抽出来的文本上限，防止一个百万行的工作表把进程拖死。
MAX_OFFICE_TEXT_CHARS = 2_000_000
# 每个工作表最多渲染多少行。
MAX_XLSX_ROWS_PER_SHEET = 2000

_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS = re.compile(r"[ \t\u3000]+")

# WordprocessingML / SpreadsheetML 的命名空间
_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_OFFICE_REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _strip_html(text: str) -> str:
    without_scripts = _SCRIPT.sub(" ", text)
    without_tags = _TAG.sub(" ", without_scripts)
    unescaped = html.unescape(without_tags)
    lines = [_WS.sub(" ", line).strip() for line in unescaped.splitlines()]
    return "\n".join(line for line in lines if line)


def _extract_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出可读错误
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "服务端未安装 pypdf，无法解析 PDF",
            status_code=501,
        ) from exc

    try:
        reader = PdfReader(data)
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:  # noqa: BLE001 - 解析库的异常类型不稳定
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "PDF 解析失败：文件可能已损坏或加密",
            status_code=422,
        ) from exc

    text = "\n\n".join(page.strip() for page in pages if page.strip())
    if not text:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "PDF 没有可提取的文本（可能是扫描件，需要 OCR）",
            status_code=422,
        )
    return text


def extract_text(filename: str, data: bytes) -> str:
    """按扩展名把文件内容转成纯文本；不支持的类型直接拒绝。"""
    if not data:
        raise AppError(ErrorCode.VALIDATION_ERROR, "文件内容为空", status_code=422)

    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if suffix in _TEXT_SUFFIXES:
        text = _decode(data)
    elif suffix in _HTML_SUFFIXES:
        text = _strip_html(_decode(data))
    elif suffix in _PDF_SUFFIXES:
        text = _extract_pdf(data)
    elif suffix in _DOCX_SUFFIXES:
        text = _extract_docx(data)
    elif suffix in _XLSX_SUFFIXES:
        text = _extract_xlsx(data)
    elif suffix in _LEGACY_OFFICE_SUFFIXES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"旧版 {suffix} 格式不支持，请另存为 {suffix}x 后再上传",
            status_code=415,
        )
    else:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"不支持的文件类型：{suffix or '无扩展名'}"
            "（支持 .txt/.md/.csv/.log/.html/.pdf/.docx/.xlsx）",
            status_code=415,
        )

    text = text.strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "解析后没有可用文本", status_code=422)
    return text


# ---------------------------------------------------------------------------
# Office（docx / xlsx）：zip + XML，只用标准库
# ---------------------------------------------------------------------------


def _open_office_archive(data: bytes, label: str) -> zipfile.ZipFile:
    """打开 Office 文档，并挡住 zip 炸弹。"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{label} 不是有效的压缩包（文件可能已损坏）",
            status_code=422,
        ) from exc

    total = sum(info.file_size for info in archive.infolist())
    if total > MAX_OFFICE_UNCOMPRESSED_BYTES:
        archive.close()
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{label} 解压后超过上限"
            f"（{MAX_OFFICE_UNCOMPRESSED_BYTES // 1024 // 1024} MB）",
            status_code=413,
        )
    return archive


def _read_member(archive: zipfile.ZipFile, name: str, label: str) -> bytes:
    """读一个成员，同时限制它解压后的大小。"""
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{label} 缺少 {name}（可能不是该格式的文件）",
            status_code=422,
        ) from exc
    if info.file_size > MAX_OFFICE_MEMBER_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{label} 内的 {name} 过大",
            status_code=413,
        )
    with archive.open(info) as handle:
        data = handle.read(MAX_OFFICE_MEMBER_BYTES + 1)
    if len(data) > MAX_OFFICE_MEMBER_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{label} 内的 {name} 过大",
            status_code=413,
        )
    return data


def _parse_xml(data: bytes, label: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"{label} 的 XML 结构无法解析（文件可能已损坏）",
            status_code=422,
        ) from exc


def _docx_paragraph_text(paragraph: ET.Element) -> str:
    """一个段落的纯文本：拼接所有 w:t，制表符与换行也保留。"""
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == f"{_W_NS}t":
            parts.append(node.text or "")
        elif node.tag == f"{_W_NS}tab":
            parts.append("\t")
        elif node.tag in (f"{_W_NS}br", f"{_W_NS}cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _docx_table_rows(table: ET.Element) -> list[str]:
    """表格渲染成一行行「制表符分隔」的文本。"""
    rows: list[str] = []
    for row in table.findall(f"{_W_NS}tr"):
        cells: list[str] = []
        for cell in row.findall(f"{_W_NS}tc"):
            paragraphs = [
                _docx_paragraph_text(node) for node in cell.iter(f"{_W_NS}p")
            ]
            cells.append(" ".join(text for text in paragraphs if text).strip())
        if any(cells):
            rows.append("\t".join(cells))
    return rows


def _extract_docx(data: bytes) -> str:
    """从 docx 里抽出正文：段落一行，表格按行渲染。"""
    archive = _open_office_archive(data, "docx")
    try:
        xml = _read_member(archive, "word/document.xml", "docx")
    finally:
        archive.close()

    root = _parse_xml(xml, "docx")
    body = root.find(f"{_W_NS}body")
    if body is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "docx 没有正文（word/document.xml 不完整）", status_code=422
        )

    lines: list[str] = []
    for child in body:
        if child.tag == f"{_W_NS}p":
            text = _docx_paragraph_text(child)
            if text:
                lines.append(text)
        elif child.tag == f"{_W_NS}tbl":
            lines.extend(_docx_table_rows(child))
        if sum(len(line) for line in lines) > MAX_OFFICE_TEXT_CHARS:
            break
    return "\n".join(lines)


def _column_index(reference: str) -> int:
    """'AB12' → 27（0 基列号）。"""
    index = 0
    for char in reference:
        if not char.isalpha():
            break
        index = index * 26 + (ord(char.upper()) - ord("A") + 1)
    return max(0, index - 1)


def _xlsx_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    """共享字符串表：si 里所有 t 拼起来。"""
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = _parse_xml(_read_member(archive, "xl/sharedStrings.xml", "xlsx"), "xlsx")
    strings: list[str] = []
    for item in root.findall(f"{_S_NS}si"):
        strings.append("".join(node.text or "" for node in item.iter(f"{_S_NS}t")))
    return strings


def _xlsx_sheet_targets(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    """返回 [(工作表名, zip 内路径)]，按 workbook 里的顺序。"""
    if "xl/workbook.xml" not in archive.namelist():
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "xlsx 缺少 xl/workbook.xml", status_code=422
        )
    workbook = _parse_xml(_read_member(archive, "xl/workbook.xml", "xlsx"), "xlsx")

    # rId → 目标路径
    targets: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in archive.namelist():
        rels = _parse_xml(
            _read_member(archive, "xl/_rels/workbook.xml.rels", "xlsx"), "xlsx"
        )
        for relation in rels.findall(f"{_PKG_REL_NS}Relationship"):
            rid = relation.get("Id")
            target = relation.get("Target")
            if not rid or not target:
                continue
            path = target.lstrip("/") if target.startswith("/") else "xl/" + target.lstrip("./")
            targets[rid] = path
    sheets: list[tuple[str, str]] = []
    container = workbook.find(f"{_S_NS}sheets")
    if container is None:
        return sheets
    for index, sheet in enumerate(container.findall(f"{_S_NS}sheet"), start=1):
        name = sheet.get("name") or f"Sheet{index}"
        rid = sheet.get(f"{_OFFICE_REL_NS}id")
        path = targets.get(rid or "")
        if not path:
            # 关系缺失时按序号猜一个常见布局；猜不到就跳过这一页
            path = f"xl/worksheets/sheet{index}.xml"
        if path in archive.namelist():
            sheets.append((name, path))
    return sheets


def _xlsx_cell_value(cell: ET.Element, shared: list[str]) -> str:
    """单元格的值文本。"""
    kind = cell.get("t")
    if kind == "inlineStr":
        inline = cell.find(f"{_S_NS}is")
        if inline is None:
            return ""
        return "".join(node.text or "" for node in inline.iter(f"{_S_NS}t"))
    value = cell.find(f"{_S_NS}v")
    raw = (value.text or "") if value is not None else ""
    if kind == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if kind == "b":
        return "TRUE" if raw.strip() in {"1", "true", "TRUE"} else "FALSE"
    return raw


def _xlsx_sheet_rows(archive: zipfile.ZipFile, path: str, shared: list[str]) -> list[str]:
    """一个工作表渲染成「制表符分隔」的行。"""
    root = _parse_xml(_read_member(archive, path, "xlsx"), "xlsx")
    data = root.find(f"{_S_NS}sheetData")
    if data is None:
        return []
    rows: list[str] = []
    for row in data.findall(f"{_S_NS}row"):
        cells: dict[int, str] = {}
        for cell in row.findall(f"{_S_NS}c"):
            reference = cell.get("r") or ""
            index = _column_index(reference) if reference else len(cells)
            cells[index] = _xlsx_cell_value(cell, shared)
        if not cells:
            continue
        width = max(cells) + 1
        rows.append("\t".join(cells.get(i, "") for i in range(width)))
        if len(rows) >= MAX_XLSX_ROWS_PER_SHEET:
            break
    return rows


def _extract_xlsx(data: bytes) -> str:
    """从 xlsx 里抽出所有工作表。"""
    archive = _open_office_archive(data, "xlsx")
    try:
        shared = _xlsx_shared_strings(archive)
        sheets = _xlsx_sheet_targets(archive)
        if not sheets:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "xlsx 里没有可读的工作表", status_code=422
            )
        lines: list[str] = []
        for name, path in sheets:
            lines.append(f"## {name}")
            lines.extend(_xlsx_sheet_rows(archive, path, shared))
            if sum(len(line) for line in lines) > MAX_OFFICE_TEXT_CHARS:
                break
        return "\n".join(lines)
    finally:
        archive.close()
