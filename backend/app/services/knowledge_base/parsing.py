"""文档解析：把上传的文件转成纯文本。

支持的范围刻意保守：

| 类型 | 处理方式 | 说明 |
|---|---|---|
| `.txt` / `.md` / `.csv` / `.log` | 解码 | 依次尝试 UTF-8、GBK、Latin-1 |
| `.html` / `.htm` | 去标签 | 正则去标签 + 反转义实体，够读正文 |
| `.pdf` | pypdf 抽取 | 扫描件抽不出文本会明确报错，而不是静默产出空文档 |
| `.docx` / `.xlsx` | Office 文本抽取 | 带解压体积和工作表遍历限制 |
| 其它 | 拒绝 | 415，不猜测 |

安全约束：**只解析、不执行**；大小上限由调用方（路由）按 `knowledge_max_upload_bytes`
检查。PDF 解析没有沙箱需求（纯 Python 解析库），但仍限制文件大小，避免解压炸弹式的
超大文档把进程拖死。
"""

from __future__ import annotations

import html
import logging
import re

from app.core.errors import AppError, ErrorCode
from app.services.knowledge_base.office_parsing import OfficeSizeLimitExceeded, extract_office

logger = logging.getLogger(__name__)

_TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".log", ".rst"}
_HTML_SUFFIXES = {".html", ".htm"}
_PDF_SUFFIXES = {".pdf"}

_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS = re.compile(r"[ \t\u3000]+")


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
    elif suffix in {".docx", ".xlsx"}:
        try:
            text = extract_office(suffix, data)
        except OfficeSizeLimitExceeded as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "Office 文件解压后超过体积上限", status_code=413
            ) from exc
        except ImportError as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "服务端缺少 Office 解析依赖", status_code=501
            ) from exc
        except Exception as exc:  # noqa: BLE001 - Office libraries raise different parse errors
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "Office 解析失败：文件损坏、格式无效或超出解析限制",
                status_code=422,
            ) from exc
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
