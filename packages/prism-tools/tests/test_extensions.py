import hashlib
import io
import json
import unittest
import zipfile
from unittest.mock import patch

from prism_tools import ToolRegistry, diagnostics, extensions
from prism_tools.engines.shared.recognition import lines as ocr_lines
from prism_tools.engines.shared.recognition import table as ocr_table

try:
    import defusedxml
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image
    from pptx import Presentation
    from pypdf import PdfWriter
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        FloatObject,
        NameObject,
        TextStringObject,
    )
except ImportError:
    defusedxml = None


def _archive(parts):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, body in parts.items():
            archive.writestr(name, body)
    return stream.getvalue()


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.files = {
            "a": b"key,val\nx,1\nx,2\n",
            "b": b"key,name\nx,OK\n",
            "api": json.dumps({"paths": {"/": {"get": {"responses": {"200": {}}}}}}).encode(),
        }

    def check_group(self, kind, path):
        values = {
            "path": path,
            "paths": ["a", "b"],
            "manifest": {"a": hashlib.sha256(self.files["a"]).hexdigest()},
            "query": "key",
            "key": "key",
            "row": "key",
            "column": "val",
            "degrees": 3,
            "threshold": 110,
            "value": 0,
        }
        results = {}
        for tool in self.registry.list(kit=kind + "Insights"):
            with self.subTest(name=tool.name):
                args = {k: values[k] for k in tool.arguments}
                result = self.registry.execute(tool.name, args, read_bytes=self.files.__getitem__)
                self.assertIsNotNone(result)
                results[tool.name] = result
        return results

    def test_core(self):
        out = {}
        for kind in ("file", "text", "knowledge", "data", "api"):
            out.update(self.check_group(kind, "api" if kind == "api" else "a"))
        self.assertEqual(len(out), 24)
        self.assertEqual(len(out["data.join"]), 2)
        self.assertEqual(out["data.quantiles"]["median"], 1.5)
        self.assertEqual(out["data.unique_key"]["duplicates"], ["x"])
        self.assertEqual(out["api.unsecured"], [{"method": "GET", "path": "/"}])
        self.assertTrue(out["file.verify_manifest"]["a"])
        self.assertEqual(len(out["knowledge.search"]), 2)
        self.assertEqual(len(extensions.TOOLS), 44)

    @unittest.skipUnless(defusedxml, "Requires office")
    def test_documents(self):
        pdf = PdfWriter()
        pdf.add_blank_page(width=100, height=200)
        word = Document()
        word.add_paragraph("{{customer}}")
        excel = Workbook()
        excel.active.merge_cells("A1:B1")
        ppt = Presentation()
        ppt.slides.add_slide(ppt.slide_layouts[0])
        out = {}
        for kind, write in [
            ("pdf", pdf.write),
            ("word", word.save),
            ("excel", excel.save),
            ("ppt", ppt.save),
            ("ocr", lambda f: Image.new("RGB", (16, 16), "white").save(f, "PNG")),
        ]:
            stream = io.BytesIO()
            write(stream)
            self.files[kind] = stream.getvalue()
            out.update(self.check_group(kind, kind))
        self.assertEqual(len(out), 20)
        self.assertEqual(out["word.placeholders"], ["customer"])
        self.assertEqual(out["excel.merged_ranges"][0]["range"], "A1:B1")
        self.assertEqual(out["ppt.animations"][0]["nodes"], 0)
        self.assertEqual(out["pdf.blank_candidates"], [1])
        self.assertTrue(out["ocr.binarize"][1].startswith(b"\x89PNG"))

    @unittest.skipUnless(defusedxml, "Requires office")
    def test_pdf_structure(self):
        pdf = PdfWriter()
        page = pdf.add_blank_page(width=100, height=200)
        pdf.add_blank_page(width=100, height=200)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        content = DecodedStreamObject()
        content.set_data(b"BT /F1 12 Tf (Hello) Tj ET")
        page[NameObject("/Contents")] = pdf._add_object(content)
        link = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/Link"),
                NameObject("/Rect"): ArrayObject(
                    [FloatObject(0), FloatObject(0), FloatObject(10), FloatObject(10)]
                ),
                NameObject("/A"): DictionaryObject(
                    {
                        NameObject("/S"): NameObject("/URI"),
                        NameObject("/URI"): TextStringObject("https://example.com"),
                    }
                ),
            }
        )
        page[NameObject("/Annots")] = ArrayObject([pdf._add_object(link)])
        pdf.add_metadata({"/Title": "Demo"})
        stream = io.BytesIO()
        pdf.write(stream)
        self.files["text.pdf"] = stream.getvalue()

        fonts = self.registry.execute("pdf.fonts", {"path": "text.pdf"}, read_bytes=self.files.__getitem__)
        self.assertEqual(fonts[0]["fonts"], ["/Helvetica"])
        self.assertFalse(fonts[0]["details"][0]["embedded"])
        self.assertFalse(fonts[0]["details"][0]["subset"])
        links = self.registry.execute("pdf.links", {"path": "text.pdf"}, read_bytes=self.files.__getitem__)
        self.assertEqual((links[0]["kind"], links[0]["url"]), ("external", "https://example.com"))
        sizes = self.registry.execute("pdf.page_sizes", {"path": "text.pdf"}, read_bytes=self.files.__getitem__)
        self.assertEqual(sizes[0]["rotation"], 0)
        blanks = self.registry.execute(
            "pdf.blank_candidates", {"path": "text.pdf"}, read_bytes=self.files.__getitem__
        )
        self.assertEqual(blanks, [2])
        info = self.registry.execute("pdf.info", {"path": "text.pdf"}, read_bytes=self.files.__getitem__)
        self.assertEqual(info["rotations"], [0, 0])
        self.assertEqual(info["metadata"]["/Title"], "Demo")
        text = self.registry.execute(
            "pdf.text", {"path": "text.pdf", "page": 1}, read_bytes=self.files.__getitem__
        )
        self.assertTrue(text["has_text"])
        self.assertEqual(text["chars"], 5)
        knowledge = self.registry.execute(
            "knowledge.search", {"paths": ["text.pdf"], "query": "Hello"}, read_bytes=self.files.__getitem__
        )
        self.assertEqual((knowledge[0]["path"], knowledge[0]["page"]), ("text.pdf", 1))
        self.assertEqual(knowledge[0]["start_line"], 1)

    @unittest.skipUnless(defusedxml, "Requires office")
    def test_office_structure_xml(self):
        self.files["revisions"] = _archive(
            {
                "word/document.xml": b"""<w:document
                    xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p>
                    <w:ins w:id="1" w:author="Alice" w:date="2026-01-01T00:00:00Z">
                    <w:r><w:t>New</w:t></w:r></w:ins>
                    <w:rPrChange w:id="2" w:author="Bob" w:date="2026-01-02T00:00:00Z"><w:rPr/></w:rPrChange>
                    </w:p></w:body></w:document>""",
                "word/header1.xml": b"""<w:hdr
                    xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                    <w:p><w:r><w:t>{{header}}</w:t></w:r></w:p></w:hdr>""",
            }
        )
        revisions = self.registry.execute(
            "word.revisions", {"path": "revisions"}, read_bytes=self.files.__getitem__
        )
        self.assertEqual({item["change"] for item in revisions}, {"ins", "rPrChange"})
        self.assertEqual({item["date"] for item in revisions}, {"2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"})
        placeholders = self.registry.execute(
            "word.placeholders", {"path": "revisions"}, read_bytes=self.files.__getitem__
        )
        self.assertIn("header", placeholders)

        self.files["names"] = _archive(
            {
                "xl/workbook.xml": b"""<workbook
                    xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
                    <definedNames><definedName name="Total" localSheetId="0" hidden="1">Data!$A$1</definedName>
                    </definedNames></workbook>"""
            }
        )
        ranges = self.registry.execute("excel.named_ranges", {"path": "names"}, read_bytes=self.files.__getitem__)
        self.assertTrue(ranges[0]["hidden"])
        self.assertEqual(ranges[0]["local_sheet_id"], "0")

    def test_ocr_helpers(self):
        rows = [
            {"text": "A", "score": 0.9, "bounds": [10, 0, 20, 10]},
            {"text": "B", "score": 0.8, "bounds": [50, 1, 60, 11]},
            {"text": "C", "score": 0.9, "bounds": [10, 20, 20, 30]},
            {"text": "D", "score": 0.8, "bounds": [50, 19, 60, 29]},
        ]
        self.assertEqual(ocr_lines(rows), [["A", "B"], ["C", "D"]])
        self.assertEqual(ocr_table(rows), [["A", "B"], ["C", "D"]])
        self.assertEqual(ocr_table(rows[:2] + rows[2:3]), [["A", "B"], ["C", ""]])

    def test_knowledge_search(self):
        self.files["dense"] = b"alpha alpha alpha"
        self.files["sparse"] = b"alpha"
        hits = self.registry.execute(
            "knowledge.search", {"paths": ["dense", "sparse"], "query": "alpha"}, read_bytes=self.files.__getitem__
        )
        self.assertEqual(hits[0]["path"], "dense")
        self.assertGreater(hits[0]["bm25"], hits[1]["bm25"])
        self.assertIsNone(hits[0]["page"])
        self.assertEqual(hits[0]["start_line"], 1)
        self.assertEqual(hits[0]["matched_lines"][0]["line"], 1)

        self.files["lines"] = b"first line\nsecond beta line\n"
        line_hits = self.registry.execute(
            "knowledge.search", {"paths": ["lines"], "query": "beta"}, read_bytes=self.files.__getitem__
        )
        self.assertEqual(line_hits[0]["matched_lines"], [{"line": 2, "text": "second beta line"}])

        self.files["cn"] = "项目预算超支了".encode()
        chinese = self.registry.execute(
            "knowledge.search", {"paths": ["cn"], "query": "预算超支"}, read_bytes=self.files.__getitem__
        )
        self.assertEqual(chinese[0]["path"], "cn")

        chunks = self.registry.execute("knowledge.chunk", {"path": "dense"}, read_bytes=self.files.__getitem__)
        self.assertEqual(chunks[0]["text"], "alpha alpha alpha")
        index = self.registry.execute(
            "knowledge.index", {"paths": ["dense", "sparse"]}, read_bytes=self.files.__getitem__
        )
        self.assertIn("alpha", index["postings"])
        self.assertEqual(index["terms"], 1)

        self.files["sim1"] = b"alpha beta"
        self.files["sim2"] = b"alpha gamma"
        similar = self.registry.execute(
            "knowledge.similar", {"paths": ["sim1", "sim2"]}, read_bytes=self.files.__getitem__
        )
        self.assertEqual(similar["shared_terms"], 1)
        self.assertGreater(similar["jaccard"], 0.0)

    def test_knowledge_vector(self):
        def embed(texts):
            return [[0.0, 1.0] if ("fruit" in text or "banana" in text) else [1.0, 0.0] for text in texts]

        registry = ToolRegistry(embed=embed)
        files = {"a": b"apple pie", "b": b"banana bread"}
        hits = registry.execute(
            "knowledge.search", {"paths": ["a", "b"], "query": "fruit"}, read_bytes=files.__getitem__
        )
        self.assertEqual(hits[0]["path"], "b")
        self.assertEqual(hits[0]["bm25"], 0.0)
        self.assertGreater(hits[0]["vector"], 0.0)

    def test_limits(self):
        with self.assertRaises(ValueError):
            self.registry.execute("knowledge.index", {"paths": ["x", "x"]}, read_bytes=lambda _: b"")
        with self.assertRaises(PermissionError):
            self.registry.execute("pdf.links", {"path": "unbound"})
        with self.assertRaises(ValueError):
            self.registry.execute("text.normalize", {"path": "a", "extra": 1}, read_bytes=self.files.__getitem__)

    def test_doctor(self):
        self.assertTrue(diagnostics.health(self.registry)["core_ok"])
        self.assertIn("mcp>=2.3,<3", diagnostics.requirements("all"))
        with patch("prism_tools.diagnostics.subprocess.run") as run:
            with self.assertRaises(ValueError):
                diagnostics.install("--help")
            run.assert_not_called()
            diagnostics.install("workflow")
            self.assertEqual(run.call_args.args[0][-1], "PyYAML>=6")
