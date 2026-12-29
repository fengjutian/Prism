import io
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path

from prism_tools import ToolRegistry
from prism_tools.engines.local import secure_archive

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from docx import Document
except ImportError:
    Document = None

try:
    from openpyxl import Workbook
except ImportError:
    Workbook = None

try:
    from pptx import Presentation
except ImportError:
    Presentation = None


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.inputs = {"sample.txt": b"abc", "home.html": b"<title>Demo</title><h1>Hello</h1>"}

    def run_tool(self, name, **args):
        return self.registry.execute(name, args, read_bytes=self.inputs.__getitem__)

    def test_archives(self):
        for kind, params in [("zip", {}), ("tar", {"compression": "gzip"})]:
            filename, data = self.run_tool(kind + ".create", files=["sample.txt"], **params)[0]
            self.inputs[filename] = data
            self.assertIn("sample.txt", str(self.run_tool(kind + ".list", path=filename)))
        with self.assertRaises(ValueError):
            self.run_tool("zip.create", files=["../private"])

    def test_encrypted(self):
        try:
            secure_archive.binary()
        except ValueError:
            self.skipTest("7-Zip not available")
        self.registry = ToolRegistry(resolve_secret=lambda key: {"secret": "test-password"}[key])
        for kind in ("archive7z", "zip_aes"):
            filename, data = self.run_tool(kind + ".create", files=["sample.txt"], password_ref="secret")[0]
            self.inputs[filename] = data
            self.assertIn("sample.txt", str(self.run_tool(kind + ".list", path=filename, password_ref="secret")))

    @unittest.skipUnless(hasattr(sqlite3.Connection, "serialize"), "requires SQLite snapshot support")
    def test_database(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("create table demo(id integer)")
            db.execute("insert into demo values(3)")
            self.inputs["demo.db"] = db.serialize()
        result = self.run_tool("database.query", path="demo.db", table="demo", columns=["id"])
        self.assertEqual(result["rows"], [[3]])
        with self.assertRaises(ValueError):
            self.run_tool("database.count", path="demo.db", table="unknown")

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", "-b", "main", tmp], check=True)
            self.registry = ToolRegistry(repository=tmp)
            self.assertIn("main", str(self.run_tool("git.current")))
            self.assertEqual(self.run_tool("git.status")["text"], "")
            with self.assertRaises(ValueError):
                self.run_tool("git.status", repo="..")

    def test_workflow(self):
        self.inputs["flow.json"] = json.dumps(
            {"name": "test", "nodes": [{"id": "hello", "kind": "noop"}]}
        ).encode()
        self.assertTrue(self.run_tool("workflow.validate", path="flow.json")["valid"])
        self.assertIn(b"hello", self.run_tool("workflow.diagram", path="flow.json")[1])
        self.assertIn("home.html", self.run_tool("site.assets", path="home.html")["files"])

    @unittest.skipUnless(find_spec("docx"), "requires office")
    def test_office(self):
        for kind, args, check in [
            ("word", {"title": "Hi", "text": "Hello"}, "info"),
            ("excel", {"sheet": "Data", "rows": [["one"], [1]]}, "sheets"),
            ("ppt", {"slides": [{"title": "Hi", "text": "Hello"}]}, "info"),
        ]:
            ext, data = self.run_tool(kind + ".create", **args)
            path = "test." + ext
            self.inputs[path] = data
            self.assertTrue(self.run_tool(kind + "." + check, path=path))
        self.inputs["t.csv"] = b"a,b\n1,2\n"
        self.assertEqual(self.run_tool("data.inspect", path="t.csv")["rows"], 1)
        self.assertTrue(self.run_tool("file.inventory", files=["sample.txt"]))

    @unittest.skipUnless(find_spec("docx") and Document and Workbook and Presentation, "requires office")
    def test_office_structure(self):
        _, data = self.run_tool("word.create", title="Hi", text="Hello")
        self.inputs["info.docx"] = data
        info = self.run_tool("word.info", path="info.docx")
        self.assertEqual(info["sections"], 1)
        self.assertIn("comments", info)

        doc = Document()
        paragraph = doc.add_paragraph("Hello")
        doc.add_comment(paragraph.runs, text="note", author="Alice", initials="A")
        stream = io.BytesIO()
        doc.save(stream)
        self.inputs["comments.docx"] = stream.getvalue()
        comments = self.run_tool("word.comments", path="comments.docx")["comments"]
        self.assertEqual((comments[0]["author"], comments[0]["initials"]), ("Alice", "A"))
        self.assertEqual(comments[0]["text"], "note")

        book = Workbook()
        book.active.title = "Data"
        hidden = book.create_sheet("Hidden")
        hidden.sheet_state = "hidden"
        stream = io.BytesIO()
        book.save(stream)
        self.inputs["info.xlsx"] = stream.getvalue()
        sheets = self.run_tool("excel.sheets", path="info.xlsx")["sheets"]
        self.assertEqual(
            {sheet["name"]: sheet["state"] for sheet in sheets},
            {"Data": "visible", "Hidden": "hidden"},
        )

        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide._element.set("show", "0")
        slide.notes_slide.notes_text_frame.text = "note"
        stream = io.BytesIO()
        deck.save(stream)
        self.inputs["info.pptx"] = stream.getvalue()
        info = self.run_tool("ppt.info", path="info.pptx")
        self.assertEqual((info["hidden"], info["notes"]), (1, 1))

    @unittest.skipUnless(Image and find_spec("docx"), "requires office")
    def test_image_pdf(self):
        buf = io.BytesIO()
        Image.new("RGB", (25, 25), "red").save(buf, format="PNG")
        self.inputs["im.png"] = buf.getvalue()
        self.assertEqual(self.run_tool("image.info", path="im.png")["height"], 25)
        self.inputs["doc.pdf"] = self.run_tool("pdf.images", paths=["im.png"])[1]
        self.assertEqual(self.run_tool("pdf.info", path="doc.pdf")["pages"], 1)

    @unittest.skipUnless(find_spec("jsonschema") and Image, "requires developer")
    def test_developer(self):
        self.inputs["hello.py"] = b"import json\n"
        self.assertIn("json", str(self.run_tool("code.imports", path="hello.py")))

    @unittest.skipUnless(find_spec("tree_sitter_python"), "requires tree-sitter")
    def test_navigation(self):
        self.inputs["hello.py"] = b"def hello(): pass"
        self.assertEqual(self.run_tool("code.symbols", paths=["hello.py"])["items"][0]["name"], "hello")

    def test_core_csv(self):
        self.inputs["input.csv"] = b"item,count\nabc,1\n"
        self.assertEqual(self.run_tool("data.inspect", path="input.csv")["rows"], 1)

    @unittest.skipIf(find_spec("docx"), "only runs in the minimal installation")
    def test_missing_extra(self):
        with self.assertRaisesRegex(ImportError, "prism-tools"):
            self.run_tool("word.create", title="doc", text="body")

    @unittest.skipUnless(find_spec("playwright") and Image, "requires browser")
    def test_browser(self):
        self.assertIn("Hello", str(self.run_tool("browser.headings", path="home.html")))
        self.assertTrue(
            self.run_tool("site.snapshot", path="home.html", viewport={"width": 390, "height": 844})[1].startswith(
                b"\x89PNG"
            )
        )

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe") and find_spec("docx"), "requires ffmpeg"
    )
    def test_media(self):
        with tempfile.TemporaryDirectory() as folder:
            for kind, ext, source in [("audio", "wav", "anullsrc"), ("video", "mp4", "color=blue:s=64x64")]:
                filename = "input." + ext
                subprocess.run(
                    ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", source, "-t", "1", filename],
                    cwd=folder,
                    check=True,
                )
                self.inputs[filename] = (Path(folder) / filename).read_bytes()
                self.assertTrue(self.run_tool(kind + ".info", path=filename))
