"""OCR：扫描件文本识别的可插拔实现。

为什么是「可插拔」而不是「装一个就完事」：

- OCR 引擎的**部署形态**差异很大（系统级 tesseract、pip 包、云服务），
  硬编码任何一个都会把部署环境锁死；
- 本机默认**没有** OCR 引擎。与其让「扫描件」变成一个含糊的报错，
  不如给一条能照着做的提示：装什么、怎么配。

因此这里只做四件事：

1. 定义 provider 协议（`ocr(filename, data, pages) -> {页码: 文本}`）；
2. 提供 `disabled` 实现——明确报错并说明怎么启用；
3. 提供 `local` 实现——`rapidocr`（ONNX，纯 wheel）+ `pymupdf` 渲染，
   装上依赖就能跑，不需要任何系统级二进制；
4. 保留 `pytesseract` 实现——系统里已经装了 tesseract 的部署用它。

**为什么按页返回**：混合型 PDF（文本封面 + 扫描正文）里，只有部分页
需要 OCR。协议返回 `{页码: 文本}`，worker 才能把「文本层的页」和
「OCR 出来的页」按页序拼回去——整篇级判断会把扫描部分静默丢掉。

**不做什么**：不联网、不调云 OCR、不在导入期下载模型。这些都会把
「能离线跑的知识库」变成一个有外部依赖的服务。

选择哪个引擎由 `KNOWLEDGE_OCR_PROVIDER` 环境变量指定：留空或 `auto`
时优先用 `local`，依赖不在就退回去并说明原因；`pytesseract` 强制用
系统 tesseract；`disabled` 明确关掉。
"""

from __future__ import annotations

import contextlib
import io
import logging
import threading
from functools import partial
from importlib import import_module
from typing import Protocol, runtime_checkable

from app.core.config import settings

_load_pymupdf = partial(import_module, "pymupdf")
_load_rapidocr = partial(import_module, "rapidocr")
_load_pytesseract = partial(import_module, "pytesseract")
_load_image = partial(import_module, "PIL.Image")
_load_pypdfium2 = partial(import_module, "pypdfium2")

logger = logging.getLogger(__name__)

# OCR 引擎能处理的图片后缀
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

# PDF 渲染需要的 DPI：150 是扫描件 OCR 的常规取值，再高只是更慢
_RENDER_DPI = 150

# pymupdf 渲染 PDF 页用的缩放矩阵。2.0 ≈ 144 DPI，和扫描件 OCR 的
# 常规精度相当；再大只会线性变慢。
_PYMUPDF_SCALE = 2.0


class OcrUnavailable(RuntimeError):
    """OCR 引擎不可用：未配置、依赖缺失、或缺少外部二进制。

    与「识别失败」区分开：前者是配置问题（不该重试），后者是文件问题
    （换文件才行）。worker 会把这个异常原样写进 `index_error`。
    """


class OcrFailed(RuntimeError):
    """OCR 引擎可用，但这份文件识别不出来。"""


@runtime_checkable
class OcrProvider(Protocol):
    """OCR provider 协议。"""

    name: str

    def ocr(self, filename: str, data: bytes, pages: list[int] | None = None) -> dict[int, str]:
        """把文件识别成纯文本，返回 `{页码: 该页文字}`。

        `pages` 为 None 表示识别全部页（图片只有一个页，页码是 0）。
        指定了 `pages` 就只识别那几页——混合型 PDF 只 OCR 扫描页，
        文本层的页由调用方自己留着。
        """
        ...


class DisabledOcrProvider:
    """默认实现：明确拒绝，并说明怎么启用。"""

    name = "disabled"

    def __init__(self, reason: str = "") -> None:
        self.reason = reason or (
            "服务端未配置 OCR 引擎（设置 KNOWLEDGE_OCR_PROVIDER=local 并安装 rapidocr 与 pymupdf 后重启）"
        )

    def ocr(self, filename: str, data: bytes, pages: list[int] | None = None) -> dict[int, str]:
        raise OcrUnavailable(self.reason)


class PytesseractOcrProvider:
    """基于 pytesseract 的实现。

    图片直接交给 tesseract；PDF 需要先把每页渲染成位图——这一步用
    `pypdfium2`（纯 wheel，不需要额外系统库），没有它就只能处理图片。
    """

    name = "pytesseract"

    def __init__(self, languages: str = "", max_pages: int = 30) -> None:
        self.languages = languages or "chi_sim+eng"
        self.max_pages = max_pages

    def ocr(self, filename: str, data: bytes, pages: list[int] | None = None) -> dict[int, str]:
        try:
            pytesseract = _load_pytesseract()
        except ImportError as exc:  # pragma: no cover - 取决于部署环境
            raise OcrUnavailable(
                "配置了 pytesseract OCR，但服务端未安装 pytesseract（pip install pytesseract）"
            ) from exc

        suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
        if suffix in _IMAGE_SUFFIXES:
            return {0: self._ocr_image(pytesseract, data)}
        if suffix == ".pdf":
            return self._ocr_pdf(pytesseract, data, pages)
        raise OcrFailed(f"OCR 不支持的文件类型：{suffix or '无扩展名'}")

    def _ocr_image(self, pytesseract, data: bytes) -> str:
        try:
            Image = _load_image()
        except ImportError as exc:  # pragma: no cover - 依赖取决于部署环境
            raise OcrUnavailable("OCR 需要 Pillow（pip install pillow）") from exc

        try:
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                text = pytesseract.image_to_string(image, lang=self.languages)
        except OcrUnavailable:
            raise
        except Exception as exc:
            raise OcrFailed(f"图片 OCR 失败：{exc}") from exc
        return text.strip()

    def _ocr_pdf(self, pytesseract, data: bytes, pages: list[int] | None) -> dict[int, str]:
        try:
            pypdfium2 = _load_pypdfium2()
        except ImportError as exc:
            raise OcrUnavailable(
                "PDF 识别需要 pypdfium2 渲染页面（pip install pypdfium2）；不装它则只能识别图片"
            ) from exc

        try:
            document = pypdfium2.PdfDocument(data)
        except Exception as exc:
            raise OcrFailed(f"PDF 打开失败：{exc}") from exc

        targets = self._target_pages(len(document), pages)
        rendered: dict[int, str] = {}
        try:
            for page_index in targets:
                page = document[page_index]
                bitmap = page.render(scale=_RENDER_DPI / 72)
                image = bitmap.to_pil()
                try:
                    rendered[page_index] = pytesseract.image_to_string(image, lang=self.languages).strip()
                finally:
                    image.close()
        except OcrUnavailable:
            raise
        except Exception as exc:
            raise OcrFailed(f"PDF 识别失败：{exc}") from exc
        finally:
            with contextlib.suppress(Exception):
                document.close()

        return rendered

    def _target_pages(self, total: int, pages: list[int] | None) -> list[int]:
        targets = list(range(total)) if pages is None else [p for p in pages if 0 <= p < total]
        if len(targets) > self.max_pages:
            raise OcrFailed(f"需要 OCR 的页数（{len(targets)}）超过上限（{self.max_pages}），请拆分文件后重试")
        return targets


class LocalOcrProvider:
    """本地 OCR 实现：`rapidocr`（ONNX）+ `pymupdf` 渲染，纯 wheel。

    选它而不是 tesseract 的理由是**部署一致性**：这里不需要任何系统级
    二进制，Windows / Linux / slim 容器 / CI 装完依赖就能跑，行为一致。

    `rapidocr` 的识别引擎（ONNX 模型）随 wheel 落地，不在导入期下载；
    `pymupdf` 只负责把 PDF 页渲染成位图。
    """

    name = "local"

    def __init__(self, max_pages: int = 30) -> None:
        self.max_pages = max_pages
        self._engine = None
        self._lock = threading.Lock()

    def _get_engine(self):
        if self._engine is None:
            RapidOCR = _load_rapidocr().RapidOCR

            self._engine = RapidOCR()
        return self._engine

    def engine(self):
        """暴露底层 rapidocr 实例，供工具层的块级识别复用。

        工具层（`office/advanced/advanced_media.py`、`office/pro/pro_visual.py`）
        需要带坐标与置信度的 OCR 块，而 `ocr()` 协议只给纯文本。复用同一个
        实例是为了不在这台机器上再加载一份 ONNX 模型。
        """
        return self._get_engine()

    def ocr(self, filename: str, data: bytes, pages: list[int] | None = None) -> dict[int, str]:
        suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
        if suffix in _IMAGE_SUFFIXES:
            return {0: self._ocr_image(data)}
        if suffix == ".pdf":
            return self._ocr_pdf(data, pages)
        raise OcrFailed(f"OCR 不支持的文件类型：{suffix or '无扩展名'}")

    def _ocr_image(self, data: bytes) -> str:
        engine = self._get_engine()
        with self._lock:
            result = engine(data)
        return self._result_text(result)

    def _result_text(self, result) -> str:
        """rapidocr 的返回结构在不同版本里换过位置，两种都认。"""
        texts = getattr(result, "txts", None)
        if isinstance(texts, list | tuple):
            return "\n".join(str(line) for line in texts if str(line).strip())
        return str(texts or "").strip()

    def _ocr_pdf(self, data: bytes, pages: list[int] | None) -> dict[int, str]:
        try:
            pymupdf = _load_pymupdf()
        except ImportError as exc:
            raise OcrUnavailable("PDF 识别需要 pymupdf 渲染页面（pip install pymupdf）") from exc

        try:
            document = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise OcrFailed(f"PDF 打开失败：{exc}") from exc

        try:
            targets = self._target_pages(document.page_count, pages)
            matrix = pymupdf.Matrix(_PYMUPDF_SCALE, _PYMUPDF_SCALE)
            engine = self._get_engine()
            rendered: dict[int, str] = {}
            for page_index in targets:
                pixmap = document[page_index].get_pixmap(matrix=matrix, alpha=False)
                with self._lock:
                    result = engine(pixmap.tobytes("png"))
                text = self._result_text(result)
                if text:
                    rendered[page_index] = text
            return rendered
        except OcrUnavailable:
            raise
        except Exception as exc:
            raise OcrFailed(f"PDF 识别失败：{exc}") from exc
        finally:
            with contextlib.suppress(Exception):
                document.close()

    def _target_pages(self, total: int, pages: list[int] | None) -> list[int]:
        targets = list(range(total)) if pages is None else [p for p in pages if 0 <= p < total]
        if len(targets) > self.max_pages:
            raise OcrFailed(f"需要 OCR 的页数（{len(targets)}）超过上限（{self.max_pages}），请拆分文件后重试")
        return targets


def local_ocr_available() -> bool:
    """本地引擎的依赖是否齐全。"""
    try:
        _load_pymupdf()
        _load_rapidocr()
    except ImportError:
        return False
    return True


def get_ocr_provider() -> OcrProvider:
    """按配置返回 OCR provider。

    配置指向的引擎不可用时**不抛异常**，而是返回一个会把原因说清楚的
    provider——因为「引擎没装」是部署状态，不是调用方的错误，
    应该在任务失败信息里体现，而不是让整个 worker 崩掉。
    """
    name = (settings.knowledge_ocr_provider or "").strip().lower()
    max_pages = settings.knowledge_ocr_max_pages

    if name in {"", "auto"}:
        if local_ocr_available():
            return LocalOcrProvider(max_pages=max_pages)
        return DisabledOcrProvider("本地 OCR 引擎不可用（缺少 rapidocr 或 pymupdf，安装后重启即可启用扫描件识别）")
    if name == "local":
        if not local_ocr_available():
            return DisabledOcrProvider(
                "配置了 local OCR，但服务端未安装 rapidocr 与 pymupdf（pip install rapidocr pymupdf）"
            )
        return LocalOcrProvider(max_pages=max_pages)
    if name == "pytesseract":
        try:
            _load_pytesseract()
        except ImportError:
            return DisabledOcrProvider(
                "配置了 pytesseract OCR，但服务端未安装 pytesseract（pip install pytesseract）"
            )
        return PytesseractOcrProvider(languages=settings.knowledge_ocr_languages, max_pages=max_pages)
    if name in {"disabled", "none", "off"}:
        return DisabledOcrProvider()
    return DisabledOcrProvider(f"未知的 OCR 引擎：{name}（可用值：auto、local、pytesseract、disabled）")


def ocr_status() -> dict[str, str | bool]:
    """给接口用的引擎状态快照。"""
    provider = get_ocr_provider()
    if isinstance(provider, DisabledOcrProvider):
        return {"provider": provider.name, "available": False, "detail": provider.reason}
    return {
        "provider": provider.name,
        "available": True,
        "detail": f"OCR 引擎 {provider.name} 可用",
    }
