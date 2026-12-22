"""文档解析：把上传的文件转成纯文本。

支持的范围刻意保守：

| 类型 | 处理方式 | 说明 |
|---|---|---|
| `.txt` / `.md` / `.csv` / `.log` / `.json` | 解码 | 依次尝试 UTF-8、GBK、Latin-1 |
| `.html` / `.htm` | 去标签 | 正则去标签 + 反转义实体，够读正文 |
| `.pdf` | pypdf 抽取 | 扫描件抽不出文本会明确报错，而不是静默产出空文档 |
| `.docx` / `.xls` / `.xlsx` / `.ppt` / `.pptx` | Office 文本抽取 | 解压体积/工作表/幻灯片限制；docx 含 altChunk |
| 图片（`.png` / `.jpg` / ...） | 交给 OCR | 没有文本层，由索引 worker 走 OCR 引擎 |
| 其它 | 拒绝 | 415，不猜测 |

安全约束：**只解析、不执行**；大小上限由调用方（路由）按 `knowledge_max_upload_bytes`
检查。PDF 解析没有沙箱需求（纯 Python 解析库），但仍限制文件大小，避免解压炸弹式的
超大文档把进程拖死。

二进制（按文件头魔数判定，含伪装成 `.txt` 的图片与文档）直接 415，
不进解码链——latin-1 兜底对任意字节都不会失败，没有这道闸，
二进制会被解成乱码文本写进索引。
"""

from __future__ import annotations

import html
import io
import logging
import re
from functools import partial
from importlib import import_module

from app.core.errors import AppError, ErrorCode
from app.services.knowledge_base.office_parsing import OfficeSizeLimitExceeded, extract_office
from app.services.storage.binary_guard import assert_text_readable

_load_pypdf = partial(import_module, "pypdf")


logger = logging.getLogger(__name__)


class NeedsOcrError(AppError):
    """这份文件没有文本层，只能靠 OCR 识别。

    单独一个类型，是为了让索引 worker 能把「换个引擎也许能救」和
    「这文件就是坏的」区分开：前者去调 OCR，后者直接判失败。

    对调用方的语义没变——仍然是 422 的 AppError，消息里仍然带「扫描件」。

    多带两个字段，是为了让 worker 能把**混合型** PDF 拼回去：
    `pages` 是需要 OCR 的页码，`page_texts` 是已经抽到文本的页。
    整篇级判断会把「有文本层的封面 + 扫描正文」当成成功，
    扫描部分就静默丢了。
    """

    def __init__(
        self,
        message: str,
        *,
        pages: list[int] | None = None,
        page_texts: dict[int, str] | None = None,
    ) -> None:
        super().__init__(ErrorCode.VALIDATION_ERROR, message, status_code=422)
        self.pages = pages
        self.page_texts = page_texts or {}


# .json 也算纯文本：LLM 的结构化输出最常见的落盘格式，
# 不收它的话这类产物永远搜不到内容。
_TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".log", ".rst", ".json"}
_HTML_SUFFIXES = {".html", ".htm"}
_PDF_SUFFIXES = {".pdf"}
# 图片永远没有可提取的文本层，只能靠 OCR
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
# Office：.doc / .docx altChunk 之外的 Word 老格式（.doc）仍不解析；
# 旧版 Excel（.xls）与 PowerPoint（.ppt）各有受限的解析器。
_OFFICE_SUFFIXES = {".docx", ".xls", ".xlsx", ".ppt", ".pptx"}

# 支持的类型只有一个来源——上传接口的快筛和解析层的判断必须一致，
# 否则会出现「接口放行、解析层拒绝」这种自相矛盾的行为。
SUPPORTED_SUFFIXES = _TEXT_SUFFIXES | _HTML_SUFFIXES | _PDF_SUFFIXES | _IMAGE_SUFFIXES | _OFFICE_SUFFIXES

_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS = re.compile(r"[ \t\u3000]+")


def _decode(data: bytes, filename: str = "") -> str:
    """按 utf-8-sig → utf-8 → gbk → latin-1 依次解码。

    解码**之前**先过二进制守卫：latin-1 对任意字节都不会失败，
    没有这道闸，伪装成 `.txt` 的二进制会被解成乱码写进索引。
    文本文件的解码结果与加守卫之前逐字节一致——守卫只在判定为二进制时拦。
    """
    assert_text_readable(data, filename)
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


def extract_pdf_pages(data: bytes) -> dict[int, str]:
    try:
        PdfReader = _load_pypdf().PdfReader
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出可读错误
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "服务端未安装 pypdf，无法解析 PDF",
            status_code=501,
        ) from exc

    try:
        # pypdf 要的是**可 seek 的流**，不是裸 bytes：传 bytes 进去
        # 会抛 "'bytes' object has no attribute 'seek'"，被下面那句
        # 统一兜成「PDF 解析失败」。仓库里原来的测试用假 reader 挡着，
        # 真 PDF 从来没走过这条路。
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "PDF 解析失败：文件可能已损坏或加密",
            status_code=422,
        ) from exc

    # 逐页判断：有文本的页留着用，没文本的页交给 OCR。
    # 整篇判一次的话，「文本封面 + 扫描正文」会被当成成功，
    # 扫描的那部分就静默丢了——用户以为导入成功，搜不到内容。
    page_texts = {index: text.strip() for index, text in enumerate(pages) if text.strip()}
    missing = [index for index in range(len(pages)) if index not in page_texts]
    if not missing:
        return page_texts

    if len(page_texts) == 0:
        message = "PDF 没有可提取的文本（可能是扫描件，需要 OCR）"
    else:
        message = f"PDF 有 {len(missing)} 页没有文本层（可能是扫描件，需要 OCR）"
    raise NeedsOcrError(message, pages=missing, page_texts=page_texts)


def suffix_of(filename: str) -> str:
    """取小写扩展名（含点），没有扩展名返回空串。"""
    if "." not in filename:
        return ""
    return ("." + filename.rsplit(".", 1)[-1]).lower()


def is_supported_filename(filename: str) -> bool:
    """这个扩展名我们认不认。"""
    return suffix_of(filename) in SUPPORTED_SUFFIXES


def unsupported_type_error(filename: str) -> AppError:
    """不支持的文件类型对应的 415。消息只有一处定义，别复制。"""
    suffix = suffix_of(filename)
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        f"不支持的文件类型：{suffix or '无扩展名'}（支持 {', '.join(sorted(SUPPORTED_SUFFIXES))}）",
        status_code=415,
    )


def ensure_supported_filename(filename: str) -> str:
    """上传接口的**同步快筛**：不支持就当场 415。

    不必等后台 worker 失败一次再让用户知道——扩展名判断是确定的、
    毫秒级的；真正慢且会失败的（文件损坏、扫描件）才交给队列。
    """
    if not is_supported_filename(filename):
        raise unsupported_type_error(filename)
    return suffix_of(filename)


def extract_text(filename: str, data: bytes) -> str:
    """按扩展名把文件内容转成纯文本；不支持的类型直接拒绝。"""
    if not data:
        raise AppError(ErrorCode.VALIDATION_ERROR, "文件内容为空", status_code=422)

    suffix = suffix_of(filename)
    if suffix in _TEXT_SUFFIXES:
        text = _decode(data, filename)
    elif suffix in _HTML_SUFFIXES:
        text = _strip_html(_decode(data, filename))
    elif suffix in _PDF_SUFFIXES:
        text = "\n\n".join(extract_pdf_pages(data).values())
    elif suffix in _OFFICE_SUFFIXES:
        try:
            text = extract_office(suffix, data)
        except OfficeSizeLimitExceeded as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Office 文件解压后超过体积上限", status_code=413) from exc
        except ImportError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, "服务端缺少 Office 解析依赖", status_code=501) from exc
        except Exception as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "Office 解析失败：文件损坏、格式无效或超出解析限制",
                status_code=422,
            ) from exc
    elif suffix in _IMAGE_SUFFIXES:
        # 图片没有文本层，只能靠 OCR——但它**是**受支持的类型，
        # 所以提示要指向 OCR 而不是「不支持」。
        raise NeedsOcrError(f"图片文件（{suffix}）需要 OCR 才能识别文字")
    else:
        raise unsupported_type_error(filename)

    text = text.strip()
    if not text:
        raise AppError(ErrorCode.VALIDATION_ERROR, "解析后没有可用文本", status_code=422)
    return text
