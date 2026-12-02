"""OCR：扫描件文本识别的可插拔实现。

为什么是「可插拔」而不是「装一个就完事」：

- OCR 引擎的**部署形态**差异很大（系统级 tesseract、pip 包、云服务），
  硬编码任何一个都会把部署环境锁死；
- 本机默认**没有** OCR 引擎。与其让「扫描件」变成一个含糊的报错，
  不如给一条能照着做的提示：装什么、怎么配。

因此这里只做三件事：

1. 定义 provider 协议（`ocr(filename, data) -> str`）；
2. 提供 `disabled` 实现——默认，明确报错并说明怎么启用；
3. 提供 `pytesseract` 实现——装了 `pytesseract` + `pytesseract` 的
   tesseract 二进制（PDF 还需要 `pypdfium2` 渲染页面）才可用。

**不做什么**：不联网、不调云 OCR、不在导入期下载模型。这些都会把
「能离线跑的知识库」变成一个有外部依赖的服务。

选择哪个引擎是**部署方的决定**，由 `KNOWLEDGE_OCR_PROVIDER` 环境变量
指定；本模块只负责在选中的引擎不可用时给出可执行的错误信息。
"""

from __future__ import annotations

import contextlib
import io
import logging
from typing import Protocol, runtime_checkable

from app.core.config import settings

logger = logging.getLogger(__name__)

# OCR 引擎能处理的图片后缀
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

# PDF 渲染需要的 DPI：150 是扫描件 OCR 的常规取值，再高只是更慢
_RENDER_DPI = 150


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

    def ocr(self, filename: str, data: bytes) -> str:
        """把文件识别成纯文本；识别不出可用文本时抛 OcrFailed。"""
        ...


class DisabledOcrProvider:
    """默认实现：明确拒绝，并说明怎么启用。"""

    name = "disabled"

    def __init__(self, reason: str = "") -> None:
        self.reason = reason or (
            "服务端未配置 OCR 引擎（设置 KNOWLEDGE_OCR_PROVIDER=pytesseract 并"
            "安装 pytesseract 与 tesseract 可执行文件后重启）"
        )

    def ocr(self, filename: str, data: bytes) -> str:
        raise OcrUnavailable(self.reason)


class PytesseractOcrProvider:
    """基于 pytesseract 的实现。

    图片直接交给 tesseract；PDF 需要先把每页渲染成位图——这一步用
    `pypdfium2`（纯 wheel，不需要额外系统库），没有它就只能处理图片。
    """

    name = "pytesseract"

    def __init__(self, languages: str = "") -> None:
        self.languages = languages or "chi_sim+eng"

    def ocr(self, filename: str, data: bytes) -> str:
        try:
            import pytesseract
        except ImportError as exc:  # pragma: no cover - 取决于部署环境
            raise OcrUnavailable(
                "配置了 pytesseract OCR，但服务端未安装 pytesseract（pip install pytesseract）"
            ) from exc

        suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
        if suffix in _IMAGE_SUFFIXES:
            return self._ocr_image(pytesseract, data)
        if suffix == ".pdf":
            return self._ocr_pdf(pytesseract, data)
        raise OcrFailed(f"OCR 不支持的文件类型：{suffix or '无扩展名'}")

    def _ocr_image(self, pytesseract, data: bytes) -> str:
        try:
            from PIL import Image
        except ImportError as exc:  # pragma: no cover - Pillow 是既有依赖
            raise OcrUnavailable("OCR 需要 Pillow（pip install pillow）") from exc

        try:
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                text = pytesseract.image_to_string(image, lang=self.languages)
        except OcrUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - tesseract 的异常类型不稳定
            raise OcrFailed(f"图片 OCR 失败：{exc}") from exc
        return text.strip()

    def _ocr_pdf(self, pytesseract, data: bytes) -> str:
        try:
            import pypdfium2
        except ImportError as exc:
            raise OcrUnavailable(
                "PDF 识别需要 pypdfium2 渲染页面（pip install pypdfium2）；"
                "不装它则只能识别图片"
            ) from exc

        try:
            document = pypdfium2.PdfDocument(data)
        except Exception as exc:  # noqa: BLE001 - pdfium 抛的异常类型不稳定
            raise OcrFailed(f"PDF 打开失败：{exc}") from exc

        pages: list[str] = []
        try:
            for page_index in range(len(document)):
                page = document[page_index]
                bitmap = page.render(scale=_RENDER_DPI / 72)
                image = bitmap.to_pil()
                try:
                    pages.append(pytesseract.image_to_string(image, lang=self.languages))
                finally:
                    image.close()
        except OcrUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - 同上
            raise OcrFailed(f"PDF 识别失败：{exc}") from exc
        finally:
            with contextlib.suppress(Exception):
                document.close()

        return "\n\n".join(page.strip() for page in pages if page.strip())


def get_ocr_provider() -> OcrProvider:
    """按配置返回 OCR provider。

    配置指向的引擎不可用时**不抛异常**，而是返回一个会把原因说清楚的
    provider——因为「引擎没装」是部署状态，不是调用方的错误，
    应该在任务失败信息里体现，而不是让整个 worker 崩掉。
    """
    name = (settings.knowledge_ocr_provider or "disabled").strip().lower()
    if name in {"", "disabled", "none", "off"}:
        return DisabledOcrProvider()
    if name == "pytesseract":
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return DisabledOcrProvider(
                "配置了 pytesseract OCR，但服务端未安装 pytesseract（pip install pytesseract）"
            )
        return PytesseractOcrProvider(languages=settings.knowledge_ocr_languages)
    return DisabledOcrProvider(f"未知的 OCR 引擎：{name}（可用值：disabled、pytesseract）")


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
