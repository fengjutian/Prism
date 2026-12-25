import hashlib
import io
import json
import unittest
from unittest.mock import patch

from prism_tools import ToolRegistry, diagnostics, extensions

try:
    import defusedxml
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image
    from pptx import Presentation
    from pypdf import PdfWriter
except ImportError:
    defusedxml = None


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
