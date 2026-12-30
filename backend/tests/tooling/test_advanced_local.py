import io
import shutil
import subprocess
from email.message import EmailMessage
from xml.etree import ElementTree
from zipfile import ZipFile

import jsonschema
import pytest
from docx import Document
from icalendar import Calendar
from openpyxl import Workbook, load_workbook
from PIL import Image
from pptx import Presentation
from prism_tools.engines.advanced import advanced_personal
from pypdf import PdfReader

from app.services.tooling.office import _prism
from app.services.tooling.office.advanced import advanced_catalog, advanced_media
from app.services.tooling.office.local import local_catalog, local_files
from app.services.tooling.office.shared.dependencies import SOFFICE_TOOLS


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    root = tmp_path_factory.mktemp("copies")
    for name in ["a.txt", "b.txt", "a.md"]:
        (root / name).write_text("# Hello " + name)
    doc = Document()
    doc.add_heading("Hello", 1)
    doc.add_paragraph("Hello")
    doc.save(root / "a.docx")
    book = Workbook()
    for ws in [book.active, book.create_sheet("Other")]:
        ws.append(["label", "amount"])
        ws.append(["a", 4])
    book.save(root / "a.xlsx")
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Hello"
    deck.save(root / "a.pptx")
    Image.new("RGB", (90, 60), "white").save(root / "a.png")
    if advanced_media.pymupdf:
        for n in (1, 2):
            with advanced_media.pymupdf.open() as pdf:
                for _ in range(n):
                    pdf.new_page().insert_text((50, 50), "Hello")
                pdf.save(root / f"{n}.pdf")
    msg = EmailMessage()
    msg.set_content("Example")
    msg.add_attachment(b"ok", maintype="text", subtype="plain", filename="a.txt")
    (root / "a.eml").write_bytes(msg.as_bytes())
    for k in ("a", "b"):
        (root / f"{k}.ics").write_bytes(advanced_personal.calendar("create", values, [])[1])
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=128x96:duration=1",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=d=1",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                "a.mp4",
                "-map",
                "1:a",
                "a.wav",
            ],
            cwd=root,
            timeout=20,
            check=True,
        )
    return root


values = {
    "files": ["a.txt", "b.txt"],
    "old": "a",
    "new": "z",
    "chunk_bytes": 1024,
    "source_encoding": "utf-8",
    "target_encoding": "utf-16",
    "page": 1,
    "pages": [2],
    "overlay": "1.pdf",
    "replacements": {"Hello": "Hi"},
    "header": "top",
    "footer": "bottom",
    "picture": "a.png",
    "sheet": "Sheet",
    "row": 2,
    "column": 1,
    "series": 2,
    "chart_type": "bar",
    "title": "Topic",
    "choices": ["A", "B"],
    "text": "note",
    "x": 0,
    "y": 0,
    "width": 64,
    "height": 64,
    "rows": [["A", "B"]],
    "opacity": 0.5,
    "quality": 70,
    "brightness": 1,
    "contrast": 1,
    "axis": "horizontal",
    "speed": 1.5,
    "angle": 90,
    "audio_format": "mp3",
    "seconds": 0,
    "duration": 0.5,
    "gain_db": -4,
    "steps": ["A & B", "<end>"],
    "actors": ["A", "B"],
    "messages": [{"sender": "A", "receiver": "B", "text": "hello"}],
    "recipient": "a@example.org",
    "subject": "Demo",
    "start": "2026-03-01T10:00:00+08:00",
    "end": "2026-03-01T11:00:00+08:00",
    "location": "home",
}


@pytest.mark.parametrize("name", advanced_catalog.TOOLS)
def test_tools(name, samples, monkeypatch):
    kind, op = name.split(".")
    path = {
        "file": "a.txt",
        "pdf": "2.pdf",
        "word": "a.docx",
        "excel": "a.xlsx",
        "ppt": "a.pptx",
        "image": "a.png",
        "video": "a.mp4",
        "audio": "a.wav",
        "mail": "a.eml",
        "calendar": "a.ics",
    }.get(kind, {"markdown_word": "a.md", "ppt_markdown": "a.pptx", "pdf_text": "2.pdf"}.get(op, "a.docx"))
    if not (samples / path).exists():
        pytest.skip("optional renderer or FFmpeg not installed")
    # 这些工具要把文档转成 PDF 再渲染，**需要系统里装了 LibreOffice**。
    # CI 的后端 job 不装 LibreOffice（几百 MB），按仓库既有惯例
    # （PyMuPDF / 本地 OCR 缺失即跳过）跳过并写明原因——
    # 不能让「没装 soffice」变成一条红，那会让人误以为工具本身坏了。
    # 名单取自产品代码里的同一份常量（``SOFFICE_TOOLS``）。
    if name in SOFFICE_TOOLS and not shutil.which("soffice"):
        pytest.skip("optional LibreOffice unavailable")

    def read(path, grant_key):
        assert grant_key == "test"
        return (samples / path).read_bytes()

    # 引擎的 reader 由 app/services/tooling/office/_prism.py 组装，替换点也在那里。
    monkeypatch.setattr(_prism, "read_local_bytes", read)
    if op == "ocr" and not advanced_media.ocr.ocr_status()["available"]:
        pytest.skip("OCR disabled")
    _, fields, read_only = local_catalog.TOOLS[name]
    params = dict(values, path=path, paths=[path, {"calendar": "b.ics", "file": "b.txt"}.get(kind, path)])
    if op == "stack":
        params["sheet"] = "Joined"
    args = {k: params[k] for k in fields.split()}
    props = {k: local_catalog.FIELDS[k] for k in args}
    advanced_catalog.constrain(name, props)
    jsonschema.validate(args, {"type": "object", "properties": props})
    result = local_files.process(name, args, "test")
    if read_only:
        assert isinstance(result, dict) and result
        if op == "conflicts":
            assert len(result["conflicts"]) == 1
        return
    ext, data = result
    assert data
    src = io.BytesIO(data)
    if ext == "zip":
        with ZipFile(src) as z:
            assert z.testzip() is None
    elif ext in ("svg", "drawio"):
        ElementTree.fromstring(data)
    elif ext == "ics":
        assert Calendar.from_ical(data).walk("VEVENT")
    elif ext == "eml":
        assert advanced_personal.mail("read", {}, [data])["subject"] == "Demo"
    elif ext == "docx":
        assert Document(src).paragraphs
    elif ext == "xlsx":
        assert load_workbook(src).worksheets
    elif ext == "pptx":
        assert Presentation(src).slides
    elif ext == "pdf":
        assert len(PdfReader(src).pages) == (1 if op in ("delete_pages", "office_pdf") else 2)
    elif ext in ("jpg", "png"):
        Image.open(src).verify()
    elif ext in ("wav", "mp3", "mp4"):
        subprocess.run(["ffprobe", "-v", "error", "-i", "pipe:0"], input=data, timeout=8, check=True)


def test_unsafe_mail():
    msg = EmailMessage()
    msg.set_content("sample")
    msg.add_attachment(b"blocked", maintype="text", subtype="plain", filename="../bad.txt")
    with pytest.raises(ValueError):
        advanced_personal.mail("export_attachments", {}, [msg.as_bytes()])
    with pytest.raises(ValueError):
        advanced_personal.mail("draft", dict(values, subject="x\r\nBcc: test@example.org"), [])
    with pytest.raises(ValueError):
        advanced_personal.calendar("create", dict(values, start="2026-01-01T12:00:00"), [])
