import shutil
from importlib.util import find_spec

from app.core.config import settings
from app.core.errors import AppError
from app.services.knowledge_base import ocr
from app.services.tooling.office.local import local_catalog, secure_archive


def _dependencies(tools):
    """Probe only host programs used by the corresponding registered builtins, once per page."""
    missing = {}
    checked = {}
    for tool in tools:
        if tool.execution_type != "builtin":
            continue
        name = tool.name
        programs = ()
        if name in local_catalog.quality_catalog.RENDER:
            checked["Playwright"] = find_spec("playwright") is not None
            checked["BROWSER_ENABLED"] = settings.browser_enabled
            programs = ("Playwright", "BROWSER_ENABLED")
        elif name in local_catalog.ARCHIVES:
            if "7-Zip" not in checked:
                try:
                    secure_archive.binary()
                    checked["7-Zip"] = True
                except AppError:
                    checked["7-Zip"] = False
            programs = ("7-Zip",)
        elif name in {"word.render", "word.preview", "word.layout_check", "word.export_pdf", "word.finalize"}:
            programs = ("soffice",)
            if name != "word.export_pdf":
                checked["PyMuPDF"] = find_spec("pymupdf") is not None
                programs += ("PyMuPDF",)
        elif name in local_catalog.EXTENSIONS and name.split(".", 1)[0] in {
            "pdf",
            "word",
            "excel",
            "ppt",
            "ocr",
        }:
            checked["pypdf"] = find_spec("pypdf") is not None
            checked["Pillow"] = find_spec("PIL") is not None
            checked["defusedxml"] = find_spec("defusedxml") is not None
            programs = ("pypdf", "Pillow", "defusedxml")
        elif name.startswith("video.") and name in local_catalog.TOOLS:
            programs = ("ffprobe",) if name == "video.info" else ("ffprobe", "ffmpeg")
        elif name.startswith("audio.") and name in local_catalog.TOOLS:
            programs = ("ffprobe",) if name == "audio.info" else ("ffprobe", "ffmpeg")
        elif name in {
            "convert.office_pdf",
            "ppt.render",
            "ppt.visual_review",
            "ppt.validate",
            "ppt.finalize",
            "ppt.compare",
            "ppt.ai_review",
        }:
            programs = ("soffice",)
        elif (
            name in local_catalog.advanced_catalog.TOOLS or name in local_catalog.pro_catalog.TOOLS
        ) and name.startswith(("pdf.", "image.", "ocr.")):
            if name.startswith("ocr.") or name == "pdf.searchable":
                if "RapidOCR" not in checked:
                    checked["RapidOCR"] = isinstance(ocr.get_ocr_provider(), ocr.LocalOcrProvider)
                programs = ("RapidOCR",)
            if name.startswith("pdf."):
                checked["PyMuPDF"] = find_spec("pymupdf") is not None
                programs += ("PyMuPDF",)
            if name.endswith(".ocr"):
                if "OCR" not in checked:
                    checked["OCR"] = bool(ocr.ocr_status()["available"])
                programs += ("OCR",)
        elif name.startswith("shell.go."):
            programs = ("go",)
        elif name.startswith("shell.rust."):
            programs = ("cargo",)
        for executable in programs:
            if executable not in checked:
                checked[executable] = bool(shutil.which(executable))
        missing[name] = [exe for exe in programs if not checked[exe]]
    return missing
